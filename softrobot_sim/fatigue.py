"""
Fatigue life for cyclic actuation (0 -> peak load -> 0, repeated).

TPU (hyperelastic): fatigue crack growth from the print defects, Lake-Thomas law

    dc/dN = B (T / T_c)^beta     for T > T0 = threshold * T_c,      T = 2 k W c  (Rivlin-Thomas)

With the strain energy density W at the peak of the cycle fixed, T grows in proportion to the
crack length c, so the life from the initial defect c0 (in-plane surface defect, or the weld-line
notch between layers) to the static tearing limit (T = T_c) is closed-form:

    N = c0 / (B (beta - 1)) * tau0^-beta * (1 - tau0^(beta - 1)),   tau0 = T(c0) / T_c

tau0 is exactly the static tearing utilisation computed in failure.evaluate(), so fatigue needs
no extra solves. Below the threshold the crack does not grow (endurance).

Rigid plastics (PLA / PETG), multi-material bonds and tendon anchors: stress-life (Basquin) with a
Goodman mean-stress correction for the 0 -> peak cycle (R = 0):

    S_a = S_m = u S / 2,   S_ar = S_a / (1 - S_m / S),   N = 1/2 (S_ar / (sf S))^(1/b)

where u is the static utilisation of that mode.

All coefficients are placeholders until calibrated with an observed cycles-to-failure
(`calibrate.py fatigue`), see docs/TEST_PROCEDURE.md.
"""
from __future__ import annotations

import math

import numpy as np

ENDURANCE = 1e12          # cycles reported as "no failure expected"


def crack_growth_life(tau0, c0, mat):
    """Cycles for a crack to grow from c0 until it tears statically."""
    if not (tau0 > 0) or not math.isfinite(tau0):
        return ENDURANCE
    if tau0 >= 1.0:
        return 0.0
    if tau0 < mat.fatigue_threshold:
        return ENDURANCE
    b = mat.fatigue_beta
    N = c0 / (mat.fatigue_B * (b - 1.0)) * tau0 ** (-b) * (1.0 - tau0 ** (b - 1.0))
    return float(min(N, ENDURANCE))


def basquin_life(u, b=-0.10, sf=1.0):
    """Cycles to failure for a 0 -> peak cycle whose peak has static utilisation u."""
    if not (u > 0) or not math.isfinite(u):
        return ENDURANCE
    if u >= 1.0:
        return 0.0
    sa = 0.5 * u
    sar = sa / (1.0 - sa)                       # Goodman, normalised by the static strength
    # N = 0.5 (sar/sf)^(1/b), in logs: a tiny stress would overflow the power (inf, or OverflowError
    # with plain Python floats) long before it is capped at the endurance limit
    logN = math.log10(0.5) + math.log10(float(sar) / float(sf)) / float(b)
    return float(ENDURANCE if logN >= math.log10(ENDURANCE) else 10.0 ** logN)


EXTRA_FATIGUE = {            # scalar checks (Assessment.extra) that can fail by fatigue
    "anchor_pullout": -0.10,
    "wall_rupture": -0.12,
    "wall_layer_separation": -0.12,
    "corner_layer_separation": -0.12,
    "debond_layer": -0.08,
}


def assessment_life(a):
    """(cycles, s, detail) of the weakest location of one Assessment (peak of the cycle)."""
    best = (ENDURANCE, float("nan"), "")
    cyc = getattr(a, "fatigue_cycles", None)
    if cyc is not None and len(cyc):
        i = int(np.argmin(cyc))
        best = (float(cyc[i]), float(a.s_mid[i]), a.fatigue_detail[i])
    for mode, (u, d) in a.extra.items():
        b = EXTRA_FATIGUE.get(mode.split("_seg")[0])
        if b is None:
            continue
        N = basquin_life(u, b)
        if N < best[0]:
            best = (N, float("nan"), f"{mode}: {d}")
    return best


def life_curve(steps, loads=None):
    """Cycles to failure for cyclic actuation up to each load of a sweep.
    steps: list of StepResult (planar) or dicts with an 'assess' key (3-D)."""
    out = []
    for k, st in enumerate(steps):
        a = st["assess"] if isinstance(st, dict) else st.assess
        load = (st["load"] if isinstance(st, dict) else st.load) if loads is None else loads[k]
        N, s, d = assessment_life(a)
        out.append(dict(load=float(load), cycles=N, s=s, where=d))
    return out


def load_for_life(curve, cycles):
    """Largest peak load that survives the given number of cycles (log interpolation)."""
    L = np.array([c["load"] for c in curve])
    N = np.array([max(c["cycles"], 1e-3) for c in curve])
    ok = N >= cycles
    if not ok.any():
        return 0.0
    if ok.all():
        return float(L[-1])
    i = int(np.argmin(ok))                       # first load that fails
    if i == 0:
        return 0.0
    x0, x1 = math.log10(N[i - 1]), math.log10(N[i])
    t = (math.log10(cycles) - x0) / (x1 - x0) if x1 != x0 else 1.0
    return float(L[i - 1] + t * (L[i] - L[i - 1]))


def fmt_cycles(N):
    if N >= ENDURANCE * 0.99:
        return "no fatigue failure expected"
    if N < 1:
        return "fails on the first cycle"
    for v, s in ((1e9, "billion"), (1e6, "million"), (1e3, "thousand")):
        if N >= v:
            return f"{N / v:.3g} {s} cycles"
    return f"{N:.0f} cycles"
