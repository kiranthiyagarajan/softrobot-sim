"""Build a simulation model from any input: sliced file, mesh/project, or parametric design TOML."""
from __future__ import annotations

import tomllib
from pathlib import Path

from .geometry.mesh_io import read_any
from .geometry.gcode_io import read_gcode
from .geometry.voxel import from_gcode, from_bodies
from .geometry import parametric
from .part_model import PartModel, merge_cfg
from .part_study import PartStudy
from . import progress as prog
from . import registry


GEOMETRY_EXT = (".gcode", ".gco", ".g", ".3mf", ".stl", ".obj", ".step", ".stp", ".bgcode")


def load_toml(path):
    with open(path, "rb") as f:
        return tomllib.load(f)


def find_config(file_path, explicit=None):
    if explicit:
        return Path(explicit)
    p = Path(file_path)
    stem = p.name
    for suf in (".gcode.3mf", ".3mf", ".gcode", ".stl", ".obj", ".step", ".stp", ".gco", ".g"):
        if stem.lower().endswith(suf):
            stem = stem[: -len(suf)]
            break
    cand = p.with_name(stem + ".toml")
    return cand


def voxelise_file(path, cfg, verbose=True):
    pc = merge_cfg(cfg)["part"]
    with prog.stage(0.0, 0.08, f"Opening {Path(path).name}"):
        pf = read_any(path)
    dx = float(pc.get("voxel", 0.1))
    if pf.gcode_text:
        if verbose:
            print(f"Reading toolpaths from {Path(path).name} ...")
        with prog.stage(0.08, 0.35, "Reading toolpaths"):
            gm = read_gcode(pf.gcode_text, name=Path(path).name)
        if pf.settings and not gm.settings.get("filament_type"):
            for k, v in pf.settings.items():
                gm.settings.setdefault(k, ";".join(v) if isinstance(v, list) else str(v))
        with prog.stage(0.35, 1.0, "Voxelising layers"):
            vm = from_gcode(gm, dx=dx, objects=pc.get("object") or None)
    else:
        if verbose:
            print(f"Reading geometry (unsliced) from {Path(path).name} ...")
        from .geometry.voxel import guess_material
        tm = {}
        names = pf.settings.get("filament_settings_id") or []
        types = pf.settings.get("filament_type") or []
        for t in {b.tool for b in pf.bodies}:
            g = guess_material(names[t] if t < len(names) else "", types[t] if t < len(types) else "")
            if g:
                tm[t] = g
        with prog.stage(0.08, 1.0, "Slicing the mesh"):
            vm = from_bodies(pf.bodies, dx=dx, dz=float(pc.get("layer_height", 0.2)), tool_material=tm,
                             source=Path(path).name)
    vm.warnings = list(pf.warnings) + vm.warnings
    return vm


def default_config_text(vm, guess_type):
    tools = sorted(vm.frac)
    mats = "\n".join(f'{t+1} = "{vm.tool_material.get(t) or "TPU_95A"}"' for t in tools)
    return f'''# Simulation settings for this part (edit and re-run).
# Units: mm, N, kPa.

[part]
type = "{guess_type}"        # {" | ".join(registry.part_types())}
process = "fdm"        # how it is made: {" | ".join(p.key for p in registry.processes())} (packs can add more)
axis = "auto"          # robot axis in BUILD coordinates: auto (longest) | x | y | z
base = "min"           # which end is clamped: min | max (along the axis)
clamp_length = 0.0     # mm of the base end held in the clamp (not simulated)
slice_thickness = 0.4  # mm per cross-section along the robot (merge print layers)
voxel = 0.1            # mm pixel size used to rasterise toolpaths
object = ""            # pick one object on a multi-object plate (name substring)
print_orientation = "auto"   # auto (from sliced file) | vertical | flat_y | flat_z

[materials]            # extruder number (as in the slicer) -> material name
{mats}
# use calibrated names like "TPU_95A@myprinter" after running calibrate.py

[tendons]              # (tdcr)
bend_direction = "auto"  # auto (from lumen) | +x | -x | +y | -y | angle in slice plane
friction_mu = 0.1
max_force = 30.0       # N, sweep range
antagonist_pretension = 0.0
tip_anchor_thickness = 2.0   # mm of material the tendon knot/crimp bears on
knot_diameter = 2.0
lumen_max_area = 15.0  # mm^2, larger through-holes are treated as bores

[pneumatic]            # (pneumatic)
max_pressure_kPa = 150.0
corner_radius = 0.2    # mm, inner chamber corner radius as printed
bend_direction = "auto"

[loads]
steps = 25
tip_force = [0.0, 0.0] # N, constant global tip force during the sweep
gravity = false
base_angle_deg = 90.0  # robot pointing up (90) / horizontal (0) / down (-90)

# Tendons: without [[tendon]] tables the hole farthest from the centre is pulled (planar model).
# To choose them yourself (several tendons / segments, simulated in 3-D) use Simulation > Tendons...
# in the app, or add one table per tendon:
# [[tendon]]
# hole = 1             # follow detected hole no. 1 (or: angle_deg = 0.0 and radius = 3.0, in mm)
# anchor = 40.0        # mm from the base where it is tied off (default: the tip / where its hole ends)
# max_force = 10.0     # N
'''


def build(input_path, config_path=None, overrides=None, verbose=True, write_default_config=True):
    """Return (kind, model, study, cfg). kind: 'part', 'parametric_tdcr' or 'tdcr3d'."""
    p = Path(input_path)
    if p.suffix.lower() == ".toml":
        d = load_toml(p)
        rt = registry.robot_type(d.get("type", "tdcr"))       # each robot type builds its own model
        registry.process(d.get("process"))                     # unknown process: fail early, clearly
        if rt.from_design is None:
            raise ValueError(f"robot type '{rt.key}' cannot be built from a design file")
        return rt.from_design(d, overrides)
    cfgp = find_config(p, config_path)
    user_cfg = load_toml(cfgp) if cfgp.exists() else {}
    with prog.stage(0.0, 0.6, "Reading the file"):
        vm = voxelise_file(p, user_cfg, verbose)
    if not cfgp.exists() and write_default_config:
        guess = "tdcr"
        cfgp.write_text(default_config_text(vm, guess), encoding="utf-8")
        if verbose:
            print(f"No config found - wrote a template to {cfgp} (edit it: type, clamp, loads).")
        user_cfg = load_toml(cfgp)
    cfg = merge_cfg(user_cfg)
    with prog.stage(0.6, 0.9, "Building cross-sections"):
        pm = PartModel(vm, cfg, material_overrides=overrides)
    from .part3d import build_part_models
    with prog.stage(0.9, 1.0, "Building the rod model"):
        model, study = build_part_models(pm)    # 3-D tendon model when [[tendon]] tables are given
    return "part", model, study, cfg
