"""
Print-settings study: simulate one part with many wall / infill settings using the virtual slicer.

Every variant is re-sliced virtually from the part's design (no slicer run), rebuilt into a rod
model and swept over the same load range. The as-sliced file (real toolpaths) and a virtual
re-slice at the file's own settings are included as references, so the virtual slicer's own
deviation is visible next to the differences between variants.
"""
from __future__ import annotations

import itertools
import math
import time

import numpy as np

from .part_model import PartModel
from .part_study import PartStudy
from .analysis import run_sweep, find_limits, interp_load_for_angle
from .geometry.virtual_slicer import reslice, material_volume, defaults_from
from .infill import label as pattern_label, canonical
from .materials import get_material


def variant_list(patterns, infill_pcts, wall_loops):
    return [dict(pattern=canonical(p), infill_pct=float(i), wall_loops=int(w))
            for p, i, w in itertools.product(patterns, infill_pcts, wall_loops)]


def _evaluate(pm, max_load, steps, target_angle):
    st = PartStudy(pm)
    vals = np.linspace(0.0, max_load, int(steps) + 1)
    sign = 1.0 if pm.type == "tdcr" else -1.0
    name, unit = ("tendon force", "N") if pm.type == "tdcr" else ("pressure", "kPa")
    sw = run_sweep(pm.rod, st.load_case, vals, pm.ctx, name, unit, extra_checks=st._extra, angle_sign=sign)
    if not sw.steps:
        return {"ok": False, "message": "no equilibrium at the first load step"}
    find_limits(sw, max_load)
    g = sw.limits.get("governing")
    G = sw.limits[g]
    out = {"ok": True, "loads": sw.loads, "angles": sw.angles,
           "max_util": [s.assess.governing()[1] for s in sw.steps],
           "governing": g, "gov_label": G["label"], "gov_kind": G["kind"], "gov_where": G.get("where", ""),
           "limit_load": G["load"], "limit_angle": G["angle"],
           "first_failure": None, "unit": unit}
    fails = [(k, v) for k, v in sw.limits.items() if k != "governing" and v["kind"] == "failure"]
    if fails:
        k, v = min(fails, key=lambda kv: kv[1]["load"])
        out["first_failure"] = {"mode": k, "label": v["label"], "load": v["load"], "angle": v["angle"]}
    out["load_for_target"] = interp_load_for_angle(sw, target_angle) if target_angle else None
    from .fatigue import life_curve
    out["cycles"] = [c["cycles"] for c in life_curve(sw.steps)]
    out["angle_at_half"] = float(np.interp(0.5 * max_load, sw.loads, sw.angles)) if sw.loads[-1] >= 0.5 * max_load \
        else None
    try:
        out["k0"] = st.tip_stiffness(0.0)
    except Exception:  # noqa
        out["k0"] = None
    return out


def _mass(vm, tool_mat):
    vol = material_volume(vm)
    g = 0.0
    for t, v in vol.items():
        m = tool_mat.get(t)
        rho = m.density if m is not None else 1200.0
        g += v * rho * 1e-6           # mm^3 * kg/m^3 -> g  (1 mm^3 = 1e-9 m^3, kg -> g 1e3)
    return g, sum(vol.values())


def run_study(vm, cfg, variants, max_load, steps=12, target_angle=None, include_sliced=True,
              material_overrides=None, progress=None, cancelled=lambda: False, on_result=None):
    """Simulate every variant. Returns list of result dicts (also passed to on_result as they finish)."""
    results = []
    base_settings = defaults_from(vm)
    jobs = []
    if include_sliced:
        lbl = "As sliced (real)" if vm.kind == "gcode" else (
            "As modelled (100 % solid)" if vm.kind == "mesh" else "As designed")
        jobs.append(("sliced", lbl, None))
        if vm.kind == "gcode":
            jobs.append(("virtual_ref", "Virtual, same settings",
                         dict(pattern=base_settings["pattern"], infill_pct=base_settings["infill_pct"],
                              wall_loops=base_settings["wall_loops"])))
    for v in variants:
        w = v['wall_loops']
        jobs.append(("variant", f"{pattern_label(v['pattern'])} {v['infill_pct']:g}% · {w} wall{'s' if w != 1 else ''}", v))
    n = len(jobs)
    for i, (kind, lbl, v) in enumerate(jobs):
        if cancelled():
            print("Study stopped.")
            break
        t0 = time.time()
        rec = {"id": i, "kind": kind, "label": lbl}
        if v:
            rec.update(pattern=v["pattern"], pattern_label=pattern_label(v["pattern"]), infill_pct=v["infill_pct"],
                       wall_loops=v["wall_loops"])
        else:
            rec.update(pattern=base_settings["pattern"], pattern_label=pattern_label(base_settings["pattern"]),
                       infill_pct=base_settings["infill_pct"] if vm.kind == "gcode" else None,
                       wall_loops=base_settings["wall_loops"] if vm.kind == "gcode" else None)
        try:
            vmi = vm if v is None else reslice(vm, wall_loops=v["wall_loops"], infill_pct=v["infill_pct"],
                                               pattern=v["pattern"])
            pm = PartModel(vmi, cfg, material_overrides=material_overrides)
            rec.update(_evaluate(pm, max_load, steps, target_angle))
            rec["mass_g"], rec["volume_mm3"] = _mass(vmi, pm.tool_mat)
            rec["eta"] = pm.info.get("infill", {}).get("eta", 1.0)
            fs = [el.section.EI0 for el in pm.elements]
            rec["EI_min"] = float(np.min(fs))
        except Exception as e:  # noqa
            rec.update(ok=False, message=f"{type(e).__name__}: {e}")
        rec["seconds"] = round(time.time() - t0, 1)
        results.append(rec)
        msg = (f"[{i+1}/{n}] {lbl}: " + (f"limit {rec['gov_label']} at {rec['limit_load']:.3g} {rec['unit']} "
                                         f"-> {rec['limit_angle']:.1f} deg, {rec['mass_g']:.2f} g"
                                         if rec.get("ok") else f"failed ({rec.get('message')})"))
        print(msg)
        if progress:
            progress((i + 1) / n)
        if on_result:
            on_result(rec)
    return results
