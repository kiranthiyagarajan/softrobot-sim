"""
Simulate a 3D-printed TPU (or TPU + PLA/PETG) continuum robot.

Inputs (best first):
  sliced Bambu Studio / OrcaSlicer project  part.gcode.3mf   (real toolpaths, settings, extruders)
  plain G-code                              part.gcode       (Bambu, Orca, Prusa, Cura)
  3MF project (unsliced, multi-part)        part.3mf
  mesh                                      part.stl / .obj
  STEP (needs `pip install gmsh`)           part.step
  parametric design                         designs/*.toml

Settings for a file come from <file>.toml next to it (a template is written the
first time), or --config.

Examples
  python simulate.py examples/files/tdcr_tpu95.gcode.3mf
  python simulate.py my_actuator.gcode.3mf --config my_actuator.toml --max-load 200
  python simulate.py designs/tdcr_notched_tpu95.toml
  python simulate.py designs/pneunet_tpu85_pla.toml --export-stl
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from softrobot_sim.loader import build
from softrobot_sim.report import write_report
from softrobot_sim.analysis import interp_load_for_angle


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="sliced .gcode.3mf / .gcode / .3mf / .stl / .obj / .step or design .toml")
    ap.add_argument("--config", help="settings TOML for a geometry file (default: <file>.toml)")
    ap.add_argument("--max-load", type=float, help="max tendon force [N] or pressure [kPa]")
    ap.add_argument("--steps", type=int, help="load steps in the sweep")
    ap.add_argument("--target-angle", type=float, help="report the load needed for this bending angle [deg]")
    ap.add_argument("--out", help="output folder (default results/<name>)")
    ap.add_argument("--export-stl", action="store_true", help="(parametric designs) export STL per material")
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args(argv)

    verbose = not a.quiet
    kind, model, study, cfg = build(a.input, a.config, verbose=verbose)
    name = Path(a.input).name.split(".")[0]
    out = Path(a.out or Path("results") / name)
    out.mkdir(parents=True, exist_ok=True)
    print(model.describe())
    extra = []
    if study is not None and study.pneu is not None:
        print(study.pneu.describe())
        extra += ["## Chambers (measured from the part)", "```", study.pneu.describe(), "```", ""]

    if a.export_stl:
        from softrobot_sim.geometry.voxel import export_stl
        vm = model.vm if hasattr(model, "vm") else None
        if vm is None:
            from softrobot_sim.geometry.parametric import tdcr_voxels
            vm = tdcr_voxels(cfg)
        for t in sorted(vm.frac):
            fn = out / f"{name}_extruder{t+1}_{vm.tool_material.get(t, 'mat')}.stl"
            n = export_stl(vm, fn, tool=t)
            print(f"wrote {fn} ({n} triangles)")
        print("Import the STL(s) into your slicer as ONE object with parts, assign extruders, slice,\n"
              "export the sliced .gcode.3mf and run simulate.py on it.")

    print(f"\nRunning load sweep ...")
    if kind == "parametric_tdcr":
        sw = model.sweep(F_max=a.max_load, steps=a.steps, verbose=verbose)
        title = f"TDCR (parametric) - {cfg.get('name', name)}"
        stiff = model.tip_stiffness
    else:
        sw = study.sweep(max_load=a.max_load, steps=a.steps, verbose=verbose)
        title = f"{'Pneumatic actuator' if model.type == 'pneumatic' else 'TDCR'} - {name}"
        stiff = study.tip_stiffness
    if not sw.steps:
        print("No equilibrium found even at the first load step.")
        return 1

    lim = sw.limits
    g = lim["governing"]
    lines = []
    if g:
        G = lim[g]
        lines.append(f"Governing limit: {G['label']} at {G['load']:.3g} {sw.load_unit} "
                     f"-> max usable bending angle {G['angle']:.1f} deg  ({G.get('where','')})")
    try:
        k0 = stiff(0.0)
        kg = stiff(lim[g]["load"]) if g else float("nan")
        lines.append(f"Lateral tip stiffness: {k0:.3f} N/mm unloaded, {kg:.3f} N/mm at the limit load")
    except Exception as e:  # noqa
        lines.append(f"(tip stiffness not computed: {e})")
    if study is not None and model.type == "pneumatic" and g:
        try:
            bf = study.blocked_force(lim[g]["load"])
            lines.append(f"Blocked tip force at {lim[g]['load']:.3g} kPa: {bf:.2f} N")
        except Exception:
            pass
    if a.target_angle:
        v = interp_load_for_angle(sw, a.target_angle)
        lines.append(f"Load for {a.target_angle:g} deg: " + (f"{v:.3g} {sw.load_unit}" if v is not None
                                                            else "not reached within the sweep"))
    print("\n" + "\n".join(lines))
    extra = ["## Key numbers", ""] + [f"- {l}" for l in lines] + [""] + extra
    rep = write_report(sw, model, out, title, extra_lines=extra)
    print(f"\nReport: {rep}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
