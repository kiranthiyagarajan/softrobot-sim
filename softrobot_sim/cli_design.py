"""
Inverse design: tell it what the robot must do, it finds the geometry or print settings.

Parametric TDCR designs (designs/*.toml, type "tdcr") -> searches the geometry
(notch depth / pitch / width, disk pitch, backbone size, tendon offset) and writes
<design>_optimized.toml.
Any other part (sliced .gcode.3mf, .gcode, .stl, pneumatic design) -> searches the print
settings (infill pattern x infill % x wall loops) with the virtual slicer.

Examples
  python design_opt.py designs/tdcr_notched_tpu95.toml --target-angle 120 --max-force 15
  python design_opt.py designs/tdcr_notched_tpu95.toml --target-angle 90 --min-cycles 1e6 --objective mass
  python design_opt.py examples/files/tdcr_tpu95.gcode.3mf --target-angle 60 --max-force 20
  python design_opt.py designs/pneunet_tpu85_pla.toml --target-angle 90 --max-force 60   (kPa)

Every candidate is simulated with the full model, including failure checks, contact and fatigue.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from softrobot_sim.inverse_design import optimize_geometry, optimize_print, summary_lines, design_to_toml
from softrobot_sim.loader import build, load_toml


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("input", help="design .toml, or a sliced / mesh part")
    ap.add_argument("--config", help="settings TOML for a geometry file (default: <file>.toml)")
    ap.add_argument("--target-angle", type=float, required=True, help="bend angle the robot must reach [deg]")
    ap.add_argument("--max-force", type=float, help="max tendon force [N] or pressure [kPa] allowed for it")
    ap.add_argument("--min-stiffness", type=float, help="min lateral tip stiffness, unloaded [N/mm]")
    ap.add_argument("--safety-factor", type=float, default=1.5, help="utilisation at the target <= 1/SF (1.5)")
    ap.add_argument("--min-cycles", type=float, help="min fatigue life of 0 -> target actuation cycles")
    ap.add_argument("--objective", choices=["stiffness", "force", "mass", "safety"], default="stiffness")
    ap.add_argument("--budget", type=int, default=45, help="geometry mode: number of simulations (45)")
    ap.add_argument("--patterns", default="grid,gyroid,honeycomb", help="print mode: infill patterns")
    ap.add_argument("--infill", default="10,20,35,60", help="print mode: infill percentages")
    ap.add_argument("--walls", default="1,2,3", help="print mode: wall loop counts")
    ap.add_argument("--out", help="output folder (default results/<name>)")
    ap.add_argument("--no-progress", action="store_true", help="no progress bar on the terminal")
    a = ap.parse_args(argv)
    from softrobot_sim.paths import resolve_input
    from softrobot_sim import progress as prog
    prog.utf8_output()
    a.input = str(resolve_input(a.input))
    with prog.terminal(False if a.no_progress else None):
        return _run(a)


def _run(a):
    from softrobot_sim import progress as prog
    targets = dict(target_angle=a.target_angle, max_force=a.max_force, min_stiffness=a.min_stiffness,
                   safety_factor=a.safety_factor, min_cycles=a.min_cycles, objective=a.objective)
    p = Path(a.input)
    name = p.name.split(".")[0]
    out = Path(a.out or Path("results") / name)
    out.mkdir(parents=True, exist_ok=True)

    design = load_toml(p) if p.suffix.lower() == ".toml" else None
    if design is not None and design.get("type", "tdcr") == "tdcr" and design.get("model", "beam") != "voxel" \
            and not design.get("segments"):
        print(f"Geometry search on {p.name} ({a.budget} simulations) ...")
        n_init = max(6, a.budget * 4 // 9)
        res = optimize_geometry(design, targets, n_init=n_init, n_refine=a.budget - n_init - 1)
        opt = out / f"{name}_optimized.toml"
        d = dict(res["best_design"])
        d["name"] = str(d.get("name", name)) + " (optimised)"
        opt.write_text("# Written by design_opt.py\n# " + "\n# ".join(summary_lines(res)) + "\n\n"
                       + design_to_toml(d), encoding="utf-8")
        print("\n" + "\n".join(summary_lines(res)))
        print(f"\nOptimised design: {opt}\n  simulate it:  python simulate.py {opt}")
    else:
        with prog.stage(0.0, 0.25, "Loading " + p.name):
            kind, model, study, cfg = build(a.input, a.config, verbose=False)
        if kind != "part":
            print("This design type has no print-settings or geometry search yet.")
            return 2
        vm = model.vm
        print(f"Print-settings search on {p.name} ...")
        with prog.stage(0.25, 1.0, "Print-settings variants"):
            res = optimize_print(vm, cfg, targets,
                                 patterns=[s.strip() for s in a.patterns.split(",") if s.strip()],
                                 infill_pcts=[float(s) for s in a.infill.split(",") if s.strip()],
                                 wall_loops=[int(s) for s in a.walls.split(",") if s.strip()])
        print("\n" + "\n".join(summary_lines(res)))
        print("\nTop 5:")
        for c in res["candidates"][:5]:
            print(f"  {'ok' if c['feasible'] else '--'} {c['label']}: "
                  + (f"{c['load_for_target']:.3g} {c.get('unit', '')} for the target" if c.get("load_for_target")
                     is not None else f"max {c.get('max_angle', 0):.0f} deg")
                  + (f", {c['mass_g']:.1f} g" if c.get("mass_g") else ""))
    keep = ("params", "label", "feasible", "violation", "reasons", "load_for_target", "util_at_target",
            "cycles_at_target", "max_angle", "k0", "mass_g", "governing", "stage")
    js = dict(mode=res["mode"], targets=res["targets"],
              candidates=[{k: c.get(k) for k in keep if k in c} for c in res["candidates"]])
    (out / f"{name}_design_search.json").write_text(json.dumps(js, indent=1, default=float), encoding="utf-8")
    print(f"All candidates: {out / (name + '_design_search.json')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
