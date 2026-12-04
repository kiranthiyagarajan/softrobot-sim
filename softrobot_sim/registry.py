"""
Registry of robot types and manufacturing processes.

Everything that differs between robot types at the level of "what is it, how is it loaded, how is it
built from a design file" lives in one RobotType entry; the physics stays in its own module
(tdcr.py, tdcr3d.py, pneumatic.py, part_model.py). Adding a robot type means writing its model and
registering it here; the loader, the server and the UI ask the registry instead of branching on names.

A Process describes how the part is made and how that changes the material data: FDM printing keeps
the layer-dependent (interlayer) strength factors of each material; moulding / casting makes the part
isotropic. Material packs (packs.py) can add processes as data, e.g.

    [process.sla]
    label = "Resin printing (SLA/DLP)"
    layered = true
    [process.sla.set]            # fields replaced in every material of the part
    layer_Kt = 1.05
    [process.sla.scale]          # fields multiplied
    kz_strength = 1.1

Design files choose one with `process = "cast"` (top level); sliced files / meshes with
`[part] process = "..."`. The default is "fdm".
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable


# ============================================================================ robot types
@dataclass(frozen=True)
class RobotType:
    key: str                          # name used in files: type = "tdcr"
    label: str                        # "Tendon-driven (TDCR)"
    short: str                        # "tendon-driven" (status bar)
    actuation: str                    # what the sweep varies: "tendon force", "pressure"
    load_unit: str                    # "N", "kPa"
    load_sign: float                  # sign convention of the bending load in the rod solver
    config_section: str               # part-config section with its loading settings
    max_load_key: str                 # key of the sweep range in that section
    default_max_load: float
    target_angle: float               # default target of the inverse design (deg)
    void_label: str                   # what its internal voids are called in the UI
    from_design: Callable | None = None   # (design dict, material overrides) -> (kind, model, study, cfg)
    part_pipeline: bool = True        # can be analysed from a sliced file or mesh
    description: str = ""

    def public(self) -> dict:
        return {k: getattr(self, k) for k in ("key", "label", "short", "actuation", "load_unit",
                                               "target_angle", "void_label", "part_pipeline",
                                               "description")} | {"from_design": self.from_design is not None}


_ROBOTS: dict[str, RobotType] = {}


def register_robot_type(rt: RobotType) -> RobotType:
    _ROBOTS[rt.key] = rt
    return rt


def robot_type(key: str | None) -> RobotType:
    k = (key or "tdcr").strip().lower()
    if k not in _ROBOTS:
        raise ValueError(f"unknown robot type '{key}' (known: {', '.join(sorted(_ROBOTS))})")
    return _ROBOTS[k]


def robot_types() -> list[RobotType]:
    return list(_ROBOTS.values())


def part_types() -> list[str]:
    """Robot types that sliced files / meshes can be analysed as ([part] type = ...)."""
    return [r.key for r in _ROBOTS.values() if r.part_pipeline]


# ============================================================================ processes
@dataclass(frozen=True)
class Process:
    key: str
    label: str
    layered: bool = True              # made layer by layer (interlayer strength matters)
    set: dict = field(default_factory=dict)      # Material fields replaced
    scale: dict = field(default_factory=dict)    # Material fields multiplied
    description: str = ""
    source: str = "built-in"          # or the name of the material pack that defines it

    def apply(self, mat):
        """The material as made by this process (a copy; the library entry is not changed)."""
        if not self.set and not self.scale:
            return mat
        changes = dict(self.set)
        for k, f in self.scale.items():
            changes[k] = float(changes.get(k, getattr(mat, k))) * float(f)
        m = mat.copy(**changes)
        m.notes = (m.notes + " | " if m.notes else "") + f"as made by: {self.label}"
        return m

    def public(self) -> dict:
        return {"key": self.key, "label": self.label, "layered": self.layered, "set": dict(self.set),
                "scale": dict(self.scale), "description": self.description, "source": self.source}


_PROCESSES: dict[str, Process] = {}


def register_process(p: Process) -> Process:
    _PROCESSES[p.key] = p
    return p


def processes() -> list[Process]:
    """Built-in processes plus those defined in installed material packs."""
    out = dict(_PROCESSES)
    try:
        from .packs import pack_processes
        for p in pack_processes():
            out.setdefault(p.key, p)              # a pack cannot replace a built-in process
    except Exception:  # noqa - a broken pack must not break the app
        pass
    return list(out.values())


def process(key: str | None) -> Process:
    k = (key or "fdm").strip().lower()
    for p in processes():
        if p.key == k:
            return p
    raise ValueError(f"unknown process '{key}' (known: {', '.join(p.key for p in processes())}; "
                     f"material packs can add more)")


def apply_process(materials: dict, key: str | None) -> dict:
    """{name: Material} -> the same materials as made by process `key`."""
    p = process(key)
    return {n: p.apply(m) for n, m in materials.items()}


# ============================================================================ built-ins
def _tdcr_design(d, overrides):
    if d.get("model", "beam") != "voxel" and (d.get("segments") or d.get("tendon")):
        return _tdcr3d_design(d, overrides)
    if d.get("model", "beam") == "voxel":
        return _voxel_design(d, overrides, "tdcr")
    from .tdcr import TDCRModel
    return "parametric_tdcr", TDCRModel(d, material_overrides=overrides), None, d


def _tdcr3d_design(d, overrides):
    from .tdcr3d import TDCR3DModel
    return "tdcr3d", TDCR3DModel(d, material_overrides=overrides), None, d


def _voxel_design(d, overrides, typ):
    from .geometry import parametric
    from .part_model import PartModel, merge_cfg
    vm = parametric.pneumatic_voxels(d) if typ == "pneumatic" else parametric.tdcr_voxels(d)
    cfg = merge_cfg(d.get("simulation", {}))
    cfg["part"]["type"] = typ
    if d.get("process") and "process" not in d.get("simulation", {}).get("part", {}):
        cfg["part"]["process"] = d["process"]
    pm = PartModel(vm, cfg, material_overrides=overrides)
    from .part3d import build_part_models
    model, study = build_part_models(pm)
    return "part", model, study, cfg


register_robot_type(RobotType(
    key="tdcr", label="Tendon-driven (TDCR)", short="tendon-driven", actuation="tendon force",
    load_unit="N", load_sign=1.0, config_section="tendons", max_load_key="max_force",
    default_max_load=30.0, target_angle=90.0, void_label="lumens / holes", from_design=_tdcr_design,
    description="Continuum robot bent by pulling a tendon through lumens (notched, disk or plain backbone)."))
register_robot_type(RobotType(
    key="tdcr3d", label="Tendon-driven, 3-D (multi-segment)", short="3-D tendon-driven",
    actuation="tendon force", load_unit="N", load_sign=1.0, config_section="tendons",
    max_load_key="max_force", default_max_load=20.0, target_angle=90.0, void_label="lumens / holes",
    from_design=_tdcr3d_design, part_pipeline=False,
    description="Several segments with 3+ tendons each: bending in any direction, workspace, payload."))
register_robot_type(RobotType(
    key="pneumatic", label="Pneumatic bending", short="pneumatic", actuation="pressure",
    load_unit="kPa", load_sign=-1.0, config_section="pneumatic", max_load_key="max_pressure_kPa",
    default_max_load=100.0, target_angle=45.0, void_label="chambers / channels",
    from_design=lambda d, o: _voxel_design(d, o, "pneumatic"),
    description="Chambered actuator (PneuNet style) that bends when pressurised."))

register_process(Process(
    key="fdm", label="FDM 3-D printing", layered=True,
    description="Filament printing: the interlayer strength factors of each material apply."))
register_process(Process(
    key="cast", label="Moulded / cast", layered=False,
    set={"kz_strength": 1.0, "kz_strain": 1.0, "kz_tear": 1.0, "layer_Kt": 1.0},
    description="Silicone or urethane cast in a mould: no layers, so the part is isotropic."))
