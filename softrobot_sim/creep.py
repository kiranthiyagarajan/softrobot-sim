"""
Creep under a sustained load (TPU is viscoelastic: a robot held at constant tendon force or
pressure keeps bending further over minutes to days).

Log-time creep law: the creep compliance grows by creep_C per decade of hold time,

    J(t) / J(t_ref) = (1 + C log10(1 + t / tau)) / (1 + C log10(1 + t_ref / tau))

t_ref is the hold time the quasi-static material curve represents (a bend test reading taken after
~10 s). The material curves are scaled by J(t_ref)/J(t) and the robot is re-solved at the same
load, which gives the bend angle (and strains, utilisation) after holding for t. Rigid plastics use
a much smaller C. C is a placeholder until calibrated from a hold test (`calibrate.py creep`).

Not modelled: recovery after unloading, hysteresis between loading and unloading, and the
Mullins softening of the first cycles.
"""
from __future__ import annotations

import math
from contextlib import contextmanager

import numpy as np

HOLD_TIMES = [10.0, 60.0, 600.0, 3600.0, 8 * 3600.0, 86400.0, 7 * 86400.0]
HOLD_LABELS = ["10 s", "1 min", "10 min", "1 h", "8 h", "1 day", "1 week"]


def compliance_ratio(mat, t):
    C, tau, tref = mat.creep_C, mat.creep_tau, mat.creep_t_ref
    return (1.0 + C * math.log10(1.0 + t / tau)) / (1.0 + C * math.log10(1.0 + tref / tau))


def model_materials(rod):
    """Distinct material objects used by a rod's sections (contact pseudo-materials excluded)."""
    seen, out = set(), []
    for el in rod.elements:
        for f in el.section.fibers:
            m = f.material
            if getattr(m, "is_contact", False) or id(m) in seen:
                continue
            seen.add(id(m))
            out.append(m)
    return out


@contextmanager
def crept(materials, t):
    """Temporarily soften the materials to their state after holding a load for t seconds."""
    saved = [(m, m.modulus_scale) for m in materials]
    try:
        for m in materials:
            m.modulus_scale = m.modulus_scale / compliance_ratio(m, t)
            m._lut = None
        yield
    finally:
        for m, s in saved:
            m.modulus_scale = s
            m._lut = None


def creep_response(rod, solve, times=None, evaluate=None):
    """Bend angle (and optional assessment) after holding the load for each time.
    solve() -> solution at the held load with the current material state."""
    times = HOLD_TIMES if times is None else times
    mats = model_materials(rod)
    out = []
    for t in times:
        with crept(mats, t):
            sol = solve()
            rec = dict(t=float(t), ok=bool(sol.ok), angle=float(sol.tip_angle_deg),
                       tip=np.asarray(sol.tip, float).tolist())
            if evaluate is not None and sol.ok:
                a = evaluate(sol)
                gm, gu = a.governing()
                rec.update(util=float(gu), governing=gm)
        out.append(rec)
    if out and out[0]["ok"]:
        a0 = out[0]["angle"]
        for r in out:
            r["drift_deg"] = r["angle"] - a0
    return out


def fit_creep_C(rod, solve, times, angles, base_material=None):
    """Creep coefficient that best reproduces the measured angle drift under a constant held load.
    Returns (C, rms error of angle / first angle)."""
    from scipy.optimize import minimize_scalar
    mats = model_materials(rod)
    target = [m for m in mats if base_material is None or m.name == base_material]
    if not target:
        raise ValueError(f"material '{base_material}' is not used by this model")
    orig = [m.creep_C for m in target]
    angles = np.asarray(angles, float)

    def cost(C):
        for m in target:
            m.creep_C = C
        pred = np.array([r["angle"] for r in creep_response(rod, solve, times)])
        # relative drift: insensitive to a stiffness offset of the quasi-static calibration
        return float(np.mean((pred / pred[0] - angles / angles[0]) ** 2))

    try:
        r = minimize_scalar(cost, bounds=(0.0, 0.4), method="bounded", options={"xatol": 1e-4})
        C = float(r.x)
        rms = math.sqrt(cost(C))
    finally:
        for m, c in zip(target, orig):
            m.creep_C = c
    return C, rms
