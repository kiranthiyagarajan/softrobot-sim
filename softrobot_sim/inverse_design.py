"""
Inverse design: give the behaviour you need, get the geometry or print settings that achieve it.

Targets (any subset; target_angle is required):
    target_angle   deg     the robot must reach this bend angle
    max_force      N/kPa   ... with no more than this tendon force / pressure
    min_stiffness  N/mm    lateral tip stiffness of the unloaded robot at least this
    safety_factor  -       max utilisation at the target angle <= 1 / safety_factor (default 1.5)
    min_cycles     -       fatigue life of 0 -> target-angle actuation cycles at least this
    objective      "stiffness" (stiffest design that still meets the targets, default) |
                   "force" (least force for the target) | "mass" (lightest) | "safety" (largest margin)

max_force defaults to the design's own actuator limit ([loads] max_tendon_force) in geometry mode.
Without it "least force" and "stiffest" would both run to extremes (a floppy noodle / a solid bar).

Two modes
    geometry  parametric TDCR designs (designs/*.toml, type "tdcr"): continuous search over notch
              depth / pitch / width, disk pitch / diameter, backbone size and tendon offset.
              Latin-hypercube sampling, then Nelder-Mead refinement of the best candidate.
    print     any opened part (sliced file, mesh, voxel design): exhaustive search over infill
              pattern x infill % x wall loops with the virtual slicer (print_study.py).

Every candidate is simulated with the full model (failure checks, contact, fatigue).
Feasible candidates rank first, then by the objective; infeasible ones by total constraint violation.
"""
from __future__ import annotations

import copy
import math
import time

import numpy as np

MIN_LAND = 1.2            # mm of solid backbone left between two notches (about 3 perimeters)
DEFAULT_TARGETS = dict(target_angle=90.0, max_force=None, min_stiffness=None, safety_factor=1.5,
                       min_cycles=None, objective="stiffness")


# ---------------------------------------------------------------------- scoring
def score(m, tg):
    """(feasible, violation, objective value to minimise, reasons) for metrics m."""
    v, why = 0.0, []
    if not m.get("ok"):
        return False, 1e6, 1e9, [m.get("message", "no equilibrium")]
    if m.get("load_for_target") is None:
        short = max(0.0, tg["target_angle"] - m.get("max_angle", 0.0)) / max(tg["target_angle"], 1.0)
        v += 1.0 + short
        why.append(f"reaches only {m.get('max_angle', 0):.0f} deg")
    else:
        if tg.get("max_force") and m["load_for_target"] > tg["max_force"]:
            v += (m["load_for_target"] - tg["max_force"]) / tg["max_force"]
            why.append(f"needs {m['load_for_target']:.3g} > {tg['max_force']:g}")
        sf = tg.get("safety_factor") or 1.0
        if m.get("util_at_target") is not None and m["util_at_target"] > 1.0 / sf:
            v += (m["util_at_target"] * sf - 1.0)
            why.append(f"utilisation {m['util_at_target']:.2f} > {1 / sf:.2f}")
        if tg.get("min_cycles") and m.get("cycles_at_target") is not None and m["cycles_at_target"] < tg["min_cycles"]:
            v += math.log10(tg["min_cycles"] / max(m["cycles_at_target"], 1.0)) / 3.0
            why.append(f"fatigue life {m['cycles_at_target']:.3g} < {tg['min_cycles']:g}")
    if tg.get("min_stiffness") and (m.get("k0") is None or not math.isfinite(m["k0"]) or m["k0"] < tg["min_stiffness"]):
        k = m.get("k0") or 0.0
        v += (tg["min_stiffness"] - k) / tg["min_stiffness"]
        why.append(f"stiffness {k:.3g} < {tg['min_stiffness']:g} N/mm")
    obj = tg.get("objective", "force")
    if obj == "stiffness":
        f = -(m.get("k0") or 0.0)
    elif obj == "mass":
        f = m.get("mass_g", 0.0)
    elif obj == "safety":
        f = m.get("util_at_target", 10.0) if m.get("util_at_target") is not None else 10.0
    else:
        f = m["load_for_target"] if m.get("load_for_target") is not None else 1e6
    return v <= 1e-9, v, f, why


def rank(cands, tg):
    for c in cands:
        c["feasible"], c["violation"], c["objective_value"], c["reasons"] = score(c, tg)
    return sorted(cands, key=lambda c: (not c["feasible"], c["violation"] if not c["feasible"] else 0.0,
                                        c["objective_value"]))


def _metrics_from_sweep(sw, tg, ctx_unit):
    """Common metrics of a load sweep (planar SweepResult)."""
    from .analysis import interp_load_for_angle
    from .fatigue import life_curve
    if not sw.steps:
        return {"ok": False, "message": "no equilibrium at the first load step"}
    L, A = sw.loads, np.abs(sw.angles)
    g = sw.limits.get("governing")
    lim = sw.limits.get(g, {})
    # usable range ends at the first failure or gap closure
    usable = min([v["load"] for k, v in sw.limits.items() if k != "governing" and v.get("kind") in ("failure", "geometry")]
                 + [L[-1]])
    max_angle = float(np.interp(usable, L, A))
    out = dict(ok=True, max_angle=max_angle, governing=g, governing_label=lim.get("label", ""),
               limit_load=lim.get("load"), unit=ctx_unit)
    F_t = interp_load_for_angle(sw, tg["target_angle"])
    if F_t is not None and F_t > usable + 1e-9:
        F_t = None                                    # only reachable past a failure / contact
    out["load_for_target"] = F_t
    U = np.array([s.assess.governing()[1] for s in sw.steps])
    if F_t is not None:
        out["util_at_target"] = float(np.interp(F_t, L, U))
        cyc = np.array([max(c["cycles"], 1e-3) for c in life_curve(sw.steps)])
        out["cycles_at_target"] = float(10 ** np.interp(F_t, L, np.log10(cyc)))
    return out


# ---------------------------------------------------------------------- geometry mode
def default_variables(design):
    """Searchable geometry of a parametric TDCR with bounds around the current values."""
    g = design.get("geometry", {})
    lay = g.get("layout", "uniform").lower()
    bb = design.get("backbone", {})
    td = design.get("tendons", {})
    V = []

    def var(path, cur, lo, hi):
        lo, hi = float(lo), float(hi)
        if hi > lo:
            V.append(dict(path=path, lo=round(lo, 3), hi=round(hi, 3), value=float(cur)))

    shape = bb.get("shape", "rect")
    H = float(bb.get("height", bb.get("diameter", 8.0)))
    if lay == "notched":
        nt = design["notches"]
        var("notches.depth", nt["depth"], 0.15 * H, 0.42 * H)
        var("notches.pitch", nt["pitch"], max(2.0, 0.5 * nt["pitch"]), 1.8 * nt["pitch"])
        var("notches.width", nt["width"], 0.8, max(1.0, 0.6 * nt["pitch"]))
    elif lay == "disks":
        dk = design["disks"]
        var("disks.pitch", dk["pitch"], max(dk["thickness"] + 1.0, 0.5 * dk["pitch"]), 1.8 * dk["pitch"])
        if shape in ("tube", "circle"):
            var("backbone.diameter", bb["diameter"], 0.6 * bb["diameter"], 1.5 * bb["diameter"])
    else:
        if shape in ("tube", "circle"):
            var("backbone.diameter", bb["diameter"], 0.6 * bb["diameter"], 1.5 * bb["diameter"])
        elif shape in ("rect", "rect_tube"):
            var("backbone.height", bb["height"], 0.6 * bb["height"], 1.5 * bb["height"])
    if "offset" in td:
        var("tendons.offset", td["offset"], 0.6 * float(td["offset"]), 1.4 * float(td["offset"]))
    return V


def _set(design, path, value):
    d = design
    keys = path.split(".")
    for k in keys[:-1]:
        d = d.setdefault(k, {})
    d[keys[-1]] = value


def _apply(design, variables, x):
    d = copy.deepcopy(design)
    for v, xi in zip(variables, x):
        _set(d, v["path"], round(float(xi), 2))
    # keep dependent dimensions consistent
    bb = d.get("backbone", {})
    if bb.get("shape") == "tube" and bb.get("inner_diameter", 0) >= 0.8 * bb.get("diameter", 1):
        bb["inner_diameter"] = round(0.5 * bb["diameter"], 2)
    nt = d.get("notches")
    if nt:
        nt["width"] = min(nt["width"], round(nt["pitch"] - MIN_LAND, 2))   # printable land between notches
        if "root_radius" in nt:
            nt["root_radius"] = min(nt["root_radius"], round(0.5 * nt["width"], 2))
    if "disks" in d and "backbone" in d and bb.get("diameter"):
        d["disks"]["diameter"] = max(d["disks"]["diameter"], round(bb["diameter"] + 4.0, 2))
    return d


def evaluate_design(design, tg, max_load=None, steps=12):
    from .tdcr import TDCRModel
    t0 = time.time()
    try:
        m = TDCRModel(design)
        F = float(max_load or (tg.get("max_force") or design.get("loads", {}).get("max_tendon_force", 30.0)) * 1.5)
        sw = m.sweep(F_max=F, steps=steps)
        out = _metrics_from_sweep(sw, tg, "N")
        try:
            out["k0"] = float(m.tip_stiffness(0.0))
        except Exception:  # noqa
            out["k0"] = None
        out["mass_g"] = float(m.rod._el_tail[0] * 1000.0)
        out["warnings"] = list(m.warnings)
    except Exception as e:  # noqa
        out = {"ok": False, "message": f"{type(e).__name__}: {e}"}
    out["seconds"] = round(time.time() - t0, 2)
    return out


def _evaluate_task(_ctx, task):
    d, tg = task
    return evaluate_design(d, tg)


def _no_setup():
    return None


def optimize_geometry(design, targets, variables=None, n_init=20, n_refine=25, seed=0, progress=None, log=print,
                      cancelled=lambda: False):
    tg = dict(DEFAULT_TARGETS, **{k: v for k, v in targets.items() if v is not None})
    if not tg.get("max_force"):
        tg["max_force"] = float(design.get("loads", {}).get("max_tendon_force", 30.0))
    variables = variables or default_variables(design)
    if not variables:
        raise ValueError("no searchable dimensions found for this design")
    lo = np.array([v["lo"] for v in variables]); hi = np.array([v["hi"] for v in variables])
    cache, cands = {}, []
    total = n_init + n_refine + 1

    def run(x, tag, done=None):
        """Evaluate (or look up) one candidate; `done` is a result already computed in a worker."""
        x = np.clip(np.round(np.asarray(x, float), 2), lo, hi)
        key = tuple(x)
        if key in cache:
            return cache[key]
        d = _apply(design, variables, x)
        from . import progress as prog
        k = len(cands)
        if done is not None:
            mtr = done
        else:
            with prog.stage(min(k / total, 1.0), min((k + 1) / total, 1.0),
                            f"Design candidate {k + 1} of up to {total}"):
                mtr = evaluate_design(d, tg)
        mtr.update(params={v["path"]: float(xi) for v, xi in zip(variables, x)}, stage=tag, id=len(cands))
        mtr["feasible"], mtr["violation"], mtr["objective_value"], mtr["reasons"] = score(mtr, tg)
        cache[key] = mtr
        cands.append(mtr)
        if progress:
            progress(min(1.0, len(cands) / total))
        if log:
            st = "ok " if mtr["feasible"] else "-- "
            desc = ", ".join(f"{p.split('.')[-1]} {val:g}" for p, val in mtr["params"].items())
            res = (f"{mtr['load_for_target']:.3g} N for {tg['target_angle']:g} deg"
                   if mtr.get("load_for_target") is not None else f"max {mtr.get('max_angle', 0):.0f} deg")
            log(f"  [{len(cands):2d}] {st}{desc}: {res}" + (f"  ({'; '.join(mtr['reasons'])})" if mtr["reasons"] else ""))
        return mtr

    # 1) current design + Latin hypercube
    run([v["value"] for v in variables], "current")
    rng = np.random.default_rng(seed)
    nd = len(variables)
    u = (np.argsort(rng.random((n_init, nd)), axis=0) + rng.random((n_init, nd))) / n_init
    rows = list(lo + u * (hi - lo))
    # the samples are independent: evaluate them on several cores, then record them in order (same
    # results, ids and log as one by one)
    from . import parallel, progress as prog
    todo, seen = [], set(cache)
    for row in rows:
        key = tuple(np.clip(np.round(np.asarray(row, float), 2), lo, hi))
        if key not in seen:
            seen.add(key)
            todo.append((key, _apply(design, variables, np.array(key))))
    with prog.stage(len(cands) / total, min((len(cands) + len(todo)) / total, 1.0), "Design candidates"):
        got = parallel.map_items(_evaluate_task, [(d, tg) for _, d in todo], setup=(_no_setup, ()),
                                 label="Design candidate", cancelled=cancelled, log=log)
    done = {key: r for (key, _), r in zip(todo, got) if r is not None}
    for row in rows:
        if cancelled():
            break
        key = tuple(np.clip(np.round(np.asarray(row, float), 2), lo, hi))
        if key in done or key in cache:
            run(row, "sample", done.get(key))

    # 2) Nelder-Mead on a penalised objective from the best candidate
    def penalised(x):
        mtr = run(x, "refine")
        f = mtr["objective_value"]
        f = f if abs(f) < 1e5 else 1e5
        return f + 1e3 * mtr["violation"]

    best = rank(list(cands), tg)[0]
    if n_refine > 0 and not cancelled():
        from scipy.optimize import minimize
        x0 = np.array([best["params"][v["path"]] for v in variables])
        simplex = [x0] + [np.clip(x0 + 0.15 * (hi - lo) * np.eye(nd)[i], lo, hi) for i in range(nd)]
        minimize(penalised, x0, method="Nelder-Mead",
                 options=dict(maxfev=n_refine, initial_simplex=np.array(simplex), xatol=0.05, fatol=1e-3))
    ranked = rank(cands, tg)
    best = ranked[0]
    best_design = _apply(design, variables, [best["params"][v["path"]] for v in variables])
    return dict(mode="geometry", targets=tg, variables=variables, candidates=ranked, best=best,
                best_design=best_design)


def design_to_toml(d):
    """Serialise a design dict (tables, arrays of tables) back to TOML text."""
    def val(v):
        if isinstance(v, bool):
            return "true" if v else "false"
        if isinstance(v, (int, float)):
            return repr(float(v)) if isinstance(v, float) else str(v)
        if isinstance(v, (list, tuple)):
            return "[" + ", ".join(val(x) for x in v) + "]"
        return '"' + str(v).replace('"', '\\"') + '"'
    lines = [f"{k} = {val(v)}" for k, v in d.items() if not isinstance(v, (dict, list)) or
             (isinstance(v, list) and not (v and isinstance(v[0], dict)))]
    for k, v in d.items():
        if isinstance(v, dict):
            lines += ["", f"[{k}]"] + [f"{kk} = {val(vv)}" for kk, vv in v.items() if not isinstance(vv, dict)]
        elif isinstance(v, list) and v and isinstance(v[0], dict):
            for item in v:
                lines += ["", f"[[{k}]]"] + [f"{kk} = {val(vv)}" for kk, vv in item.items()]
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------- print-settings mode
def optimize_print(vm, cfg, targets, patterns=("grid", "gyroid", "honeycomb"), infill_pcts=(10, 20, 35, 60),
                   wall_loops=(1, 2, 3), max_load=None, steps=12, material_overrides=None, progress=None,
                   cancelled=lambda: False, log=print):
    from .print_study import run_study, variant_list
    tg = dict(DEFAULT_TARGETS, **{k: v for k, v in targets.items() if v is not None})
    ml = float(max_load or (tg.get("max_force") or cfg.get("tendons", {}).get("max_force", 30.0)) * 1.5)
    res = run_study(vm, cfg, variant_list(patterns, infill_pcts, wall_loops), ml, steps=steps,
                    target_angle=tg["target_angle"], include_sliced=True, material_overrides=material_overrides,
                    progress=progress, cancelled=cancelled)
    cands = []
    for r in res:
        c = dict(r)
        if r.get("ok"):
            L, A = np.asarray(r["loads"]), np.abs(np.asarray(r["angles"]))
            usable = r["first_failure"]["load"] if r.get("first_failure") else r["limit_load"]
            if r.get("governing") == "contact":
                usable = min(usable, r["limit_load"])
            c["max_angle"] = float(np.interp(usable, L, A))
            F_t = r.get("load_for_target")
            if F_t is not None and F_t > usable + 1e-9:
                F_t = None
            c["load_for_target"] = F_t
            if F_t is not None:
                c["util_at_target"] = float(np.interp(F_t, L, np.asarray(r["max_util"])))
                cyc = np.maximum(np.asarray(r.get("cycles", [1e12] * len(L))), 1e-3)
                c["cycles_at_target"] = float(10 ** np.interp(F_t, L, np.log10(cyc)))
        cands.append(c)
    ranked = rank(cands, tg)
    if log and ranked:
        b = ranked[0]
        log(f"best: {b['label']} ({'meets all targets' if b['feasible'] else 'closest: ' + '; '.join(b['reasons'])})")
    return dict(mode="print", targets=tg, candidates=ranked, best=ranked[0] if ranked else None)


def summary_lines(res):
    tg, b = res["targets"], res["best"]
    lines = [f"Targets: {tg['target_angle']:g} deg" + (f" with <= {tg['max_force']:g}" if tg.get("max_force") else "")
             + (f", stiffness >= {tg['min_stiffness']:g} N/mm" if tg.get("min_stiffness") else "")
             + f", safety factor {tg.get('safety_factor') or 1:g}"
             + (f", >= {tg['min_cycles']:g} cycles" if tg.get("min_cycles") else "") + f"; objective: {tg['objective']}"]
    nf = sum(1 for c in res["candidates"] if c.get("feasible"))
    lines.append(f"{len(res['candidates'])} candidates simulated, {nf} meet all targets.")
    if b is None:
        return lines
    head = "Recommended" if b.get("feasible") else "Closest (no candidate meets all targets)"
    if res["mode"] == "geometry":
        lines.append(head + ": " + ", ".join(f"{k} = {v:g} mm" for k, v in b["params"].items()))
    else:
        lines.append(head + f": {b.get('label')}")
    if b.get("load_for_target") is not None:
        lines.append(f"  {b['load_for_target']:.3g} {b.get('unit', 'N')} for {tg['target_angle']:g} deg, "
                     f"utilisation {b.get('util_at_target', float('nan')):.2f}, "
                     f"fatigue life {b.get('cycles_at_target', float('nan')):.3g} cycles")
    lines.append(f"  max usable angle {b.get('max_angle', 0):.0f} deg (limit: {b.get('governing_label') or b.get('gov_label', '')})"
                 + (f", tip stiffness {b['k0']:.3g} N/mm" if b.get("k0") else "")
                 + (f", mass {b['mass_g']:.1f} g" if b.get("mass_g") else ""))
    if b.get("reasons"):
        lines.append("  short of: " + "; ".join(b["reasons"]))
    return lines
