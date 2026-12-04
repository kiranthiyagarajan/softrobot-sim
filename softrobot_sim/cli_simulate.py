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
  python simulate.py designs/tdcr_notched_tpu95.toml --target-angle 90 --creep     # + creep under a held load
  python simulate.py designs/tdcr3d_two_segment.toml --direction 30                 # 3-D, bend toward 30 deg
  python simulate.py designs/tdcr3d_two_segment.toml --workspace --payload 20       # workspace + payload map

Every run also reports the fatigue life (cycles of 0 -> load -> 0) along the sweep.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np

from softrobot_sim.loader import build
from softrobot_sim.report import write_report
from softrobot_sim.analysis import interp_load_for_angle
from softrobot_sim import progress as prog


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
    ap.add_argument("--creep", action="store_true",
                    help="bend angle after holding the load (target-angle load, else half of max) for 10 s - 1 week")
    g3 = ap.add_argument_group("3-D / multi-tendon robots (type = 'tdcr3d', or [[tendon]] tables)")
    g3.add_argument("--direction", type=float, default=0.0, help="bending direction [deg]: designs 0 = +y, 90 = +z; sliced parts: angle in the "
                         "slice plane, as in the tendon editor")
    g3.add_argument("--segment", type=int, help="actuate only this segment (1, 2, ...); default all")
    g3.add_argument("--payload", type=float, default=None, help="tip payload [g] (default [loads] payload_g)")
    g3.add_argument("--workspace", action="store_true", help="map the reachable workspace and payload stiffness")
    g3.add_argument("--samples", type=int, help="workspace samples (default [workspace] samples)")
    ap.add_argument("--no-progress", action="store_true", help="no progress bar on the terminal")
    a = ap.parse_args(argv)
    prog.utf8_output()
    from softrobot_sim.paths import resolve_input
    a.input = str(resolve_input(a.input))
    with prog.terminal(False if a.no_progress else None):
        return _run(a)


def _plan(a):
    """Share of the progress bar for each part of the run (rough relative durations)."""
    geometry = not a.input.lower().endswith(".toml")
    w = {"build": 1.0 if geometry else 0.08, "export": 0.05 if a.export_stl else 0.0, "sweep": 0.5,
         "stiffness": 0.25, "creep": 0.15 if a.creep else 0.0, "workspace": 2.5 if a.workspace else 0.0,
         "report": 0.12}
    tot, at, out = sum(w.values()), 0.0, {}
    for k, v in w.items():
        out[k] = (at / tot, (at + v) / tot)
        at += v
    return out


def _run(a):
    P = _plan(a)
    st = lambda k, label, indet=False: prog.stage(*P[k], label, indeterminate=indet)  # noqa: E731
    verbose = not a.quiet
    with st("build", "Loading " + Path(a.input).name):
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
        for t in prog.each(sorted(vm.frac), lambda i, n: f"Writing STL {i + 1} of {n}"):
            fn = out / f"{name}_extruder{t+1}_{vm.tool_material.get(t, 'mat')}.stl"
            n = export_stl(vm, fn, tool=t)
            print(f"wrote {fn} ({n} triangles)")
        print("Import the STL(s) into your slicer as ONE object with parts, assign extruders, slice,\n"
              "export the sliced .gcode.3mf and run simulate.py on it.")

    print(f"\nRunning load sweep ...")
    seg = (a.segment - 1) if a.segment else None
    sweep_stage = st("sweep", "Sweeping loads")
    sweep_stage.__enter__()
    if getattr(model, "is3d", False):
        pl = a.payload if a.payload is not None else 0.0
        sw = model.sweep_result(F_max=a.max_load, steps=a.steps, direction_deg=a.direction, segment=seg,
                                payload_g=pl, verbose=verbose)
        title = f"3-D TDCR - {cfg.get('name', name)} (direction {a.direction:g} deg)"
        stiff = lambda F: model.tip_stiffness(F, a.direction, seg)  # noqa: E731
    elif kind == "parametric_tdcr":
        sw = model.sweep(F_max=a.max_load, steps=a.steps, verbose=verbose)
        title = f"TDCR (parametric) - {cfg.get('name', name)}"
        stiff = model.tip_stiffness
    else:
        sw = study.sweep(max_load=a.max_load, steps=a.steps, verbose=verbose)
        title = f"{'Pneumatic actuator' if model.type == 'pneumatic' else 'TDCR'} - {name}"
        stiff = study.tip_stiffness
    sweep_stage.__exit__(None, None, None)
    if not sw.steps:
        print("No equilibrium found even at the first load step.")
        return 1

    lim = sw.limits
    g = lim["governing"]
    lines = []
    is3d = bool(getattr(model, "is3d", False))
    R = {"input": str(a.input), "name": cfg.get("name", name), "kind": kind, "type": getattr(model, "type", "tdcr"),
         "three_d": is3d, "load_name": sw.load_name, "load_unit": sw.load_unit,
         "direction_deg": a.direction if is3d else None, "segment": a.segment if is3d else None,
         "governing": g, "max_usable_angle_deg": lim[g]["angle"] if g else None,
         "load_at_limit": lim[g]["load"] if g else None,
         "limits": {k: {kk: v.get(kk) for kk in ("load", "angle", "label", "where", "kind")}
                    for k, v in lim.items() if k != "governing"},
         "sweep": [{"load": st.load, "angle_deg": st.angle, "tip_mm": st.tip, "max_util": st.assess.governing()[1],
                    "governing_mode": st.assess.governing()[0], "gap_closed": bool(st.contact),
                    "self_contact": bool(getattr(st, "self_contact", ""))} for st in sw.steps],
         "warnings": list(getattr(sw, "warnings", []) or [])}
    if g:
        G = lim[g]
        lines.append(f"Governing limit: {G['label']} at {G['load']:.3g} {sw.load_unit} "
                     f"-> max usable bending angle {G['angle']:.1f} deg  ({G.get('where','')})")
    try:
        with st("stiffness", "Tip stiffness"):
            k0 = stiff(0.0)
            kg = stiff(lim[g]["load"]) if g else float("nan")
        lines.append(f"Lateral tip stiffness: {k0:.3f} N/mm unloaded, {kg:.3f} N/mm at the limit load")
        R["tip_stiffness_N_per_mm"] = {"unloaded": k0, "at_limit": kg}
    except Exception as e:  # noqa
        lines.append(f"(tip stiffness not computed: {e})")
    if study is not None and model.type == "pneumatic" and g:
        try:
            bf = study.blocked_force(lim[g]["load"])
            lines.append(f"Blocked tip force at {lim[g]['load']:.3g} kPa: {bf:.2f} N")
            R["blocked_force_N"] = bf
        except Exception:
            pass
    if a.target_angle:
        v = interp_load_for_angle(sw, a.target_angle)
        lines.append(f"Load for {a.target_angle:g} deg: " + (f"{v:.3g} {sw.load_unit}" if v is not None
                                                            else "not reached within the sweep"))
        R["target_angle_deg"], R["load_for_target_angle"] = a.target_angle, v
    from softrobot_sim.fatigue import life_curve, load_for_life, fmt_cycles
    curve = life_curve(sw.steps)
    ref_load = (interp_load_for_angle(sw, a.target_angle) if a.target_angle else None) or \
        0.5 * (lim[g]["load"] if g else sw.loads[-1])      # half the usable range
    cyc = [c["cycles"] for c in curve]
    N_ref = 10 ** float(np.interp(ref_load, sw.loads, np.log10(np.maximum(cyc, 1e-3))))
    lines.append(f"Fatigue life of 0 -> {ref_load:.3g} {sw.load_unit} cycles: {fmt_cycles(N_ref)}; "
                 f"load for 1 million cycles: {load_for_life(curve, 1e6):.3g} {sw.load_unit} "
                 f"(placeholder coefficients until calibrated)")
    R["fatigue"] = {"reference_load": ref_load, "cycles_at_reference_load": N_ref,
                    "load_for_1e6_cycles": load_for_life(curve, 1e6)}
    if a.creep:
        from softrobot_sim.creep import creep_response, HOLD_LABELS
        if getattr(model, "is3d", False):
            act = model.actuation(ref_load, a.direction, seg)
            solve = lambda: model.solve(act, pl)  # noqa: E731
        else:
            lc = model.load_case(ref_load) if kind == "parametric_tdcr" else study.load_case(ref_load)
            solve = lambda: model.rod.solve(lc)  # noqa: E731
        with st("creep", "Creep under a held load"):
            cr = creep_response(model.rod, solve)
        lines.append(f"Creep under a held {ref_load:.3g} {sw.load_unit}: " + ", ".join(
            f"{lb} {r['angle']:.1f} deg" for lb, r in zip(HOLD_LABELS, cr) if r["ok"]))
        R["creep"] = {"held_load": ref_load,
                      "angle_deg": {lb: r["angle"] for lb, r in zip(HOLD_LABELS, cr) if r["ok"]}}
    print("\n" + "\n".join(lines))
    extra = ["## Key numbers", ""] + [f"- {l}" for l in lines] + [""] + extra
    if getattr(model, "is3d", False) and a.workspace:
        import json
        from softrobot_sim.tdcr3d import plot_workspace
        from softrobot_sim.server_api import clean
        n = int(a.samples or cfg.get("workspace", {}).get("samples", 150))
        pl = a.payload if a.payload is not None else float(cfg.get("loads", {}).get("payload_g", 0.0))
        print(f"\nWorkspace: {n} samples" + (f", payload {pl:g} g" if pl else "") + " ...")
        from softrobot_sim import parallel
        with st("workspace", f"Workspace: {n} poses"):
            ws = model.workspace(samples=n, payload_g=pl, log=print if verbose else None,
                                 setup=(parallel.rebuild_model, (a.input, a.config, None)))
        plot_workspace(ws, out / "workspace.png", title=cfg.get("name", name))
        (out / "workspace.json").write_text(json.dumps(clean(ws)), encoding="utf-8")
        sm = ws["summary"]
        wl = [f"Workspace: {sm['converged']}/{sm['samples']} samples solved, {sm['safe']} without failure; "
              f"reach {sm['reach_mm']:.1f} mm; x {sm['x_range'][0]:.0f}..{sm['x_range'][1]:.0f}, "
              f"y {sm['y_range'][0]:.0f}..{sm['y_range'][1]:.0f}, z {sm['z_range'][0]:.0f}..{sm['z_range'][1]:.0f} mm"]
        if "stiffness_median" in sm:
            wl.append(f"Payload {pl:g} g: tip stiffness {sm['stiffness_min']:.3g} - {sm['stiffness_max']:.3g} N/mm "
                      f"(median {sm['stiffness_median']:.3g}); {sm.get('safe_with_payload', 0)} poses stay safe with it")
        print("\n".join(wl))
        R["workspace"] = sm
        extra += ["## Workspace", ""] + [f"- {l}" for l in wl] + ["", "![workspace](workspace.png)", ""]
    with st("report", "Drawing figures and writing the report", indet=True):
        rep = write_report(sw, model, out, title, extra_lines=extra)
    import json
    from softrobot_sim.server_api import clean
    R["report"] = str(rep)
    (out / "results.json").write_text(json.dumps(clean(R), indent=1), encoding="utf-8")
    print(f"\nReport: {rep}\nKey numbers (for scripts): {out / 'results.json'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
