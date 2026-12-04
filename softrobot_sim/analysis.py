"""Load sweeps, limit detection (failure / contact / actuator limit) and summary."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .failure import evaluate, MODE_LABEL


@dataclass
class StepResult:
    load: float
    sol: object
    assess: object
    angle: float
    tip: np.ndarray
    contact: bool
    contact_where: str = ""
    self_contact: str = ""          # where the robot touches itself ("" = it does not)


@dataclass
class SweepResult:
    load_name: str
    load_unit: str
    steps: list
    limits: dict = field(default_factory=dict)
    warnings: list = field(default_factory=list)

    @property
    def loads(self):
        return np.array([s.load for s in self.steps])

    @property
    def angles(self):
        return np.array([s.angle for s in self.steps])

    def util_curves(self):
        modes = set()
        for s in self.steps:
            modes |= set(s.assess.max_util().keys())
        return {m: np.array([s.assess.max_util().get(m, (0, 0, ""))[0] for s in self.steps])
                for m in sorted(modes)}


def contact_state(rod, sol):
    """True if any gap (notch / disk spacing) has closed. Returns (closed, where).

    Gaps of sliced/voxelised parts carry a run id (element meta "gap"): a gap is closed when
    the outermost gap fibre has shortened by the gap length, integrated over the whole gap.
    Other gaps (parametric models, uniform stiffness) use the local closure strain."""
    elem = np.asarray(sol.elem)
    runs = {}
    for i in range(len(sol.s_mid)):
        el = rod.elements[elem[i]]
        gs = el.meta.get("gap") if el.meta else None
        if gs:
            for g in gs:
                runs.setdefault(g[0], (g, []))[1].append(i)
            continue
        for f in el.section.fibers:
            if f.is_contact:
                e = sol.eps0[i] - sol.kappa[i] * f.y
                if e.min() <= getattr(f.material, "e_close", -1.0):
                    return True, f"{el.kind} at s={sol.s_mid[i]:.1f} mm"
    if runs:
        npts = np.bincount(elem, minlength=len(rod.elements))
        for rid, (g, idx) in sorted(runs.items()):
            _, L, y = g
            idx = np.asarray(idx)
            ds = np.array([rod.elements[elem[i]].length / max(npts[elem[i]], 1) for i in idx])
            short = float(np.sum((sol.eps0[idx] - sol.kappa[idx] * y) * ds))
            if short <= -L:
                s0 = rod.elements[elem[idx[0]]].s0
                s1 = rod.elements[elem[idx[-1]]].s1
                return True, f"gap s={s0:.1f}-{s1:.1f} mm closed (edge y={y:+.1f} mm)"
    return False, ""


def _outer_radius(sec, three_d):
    """Largest distance of solid material from the section's reference line (cached)."""
    key = "_rho3" if three_d else "_rho2"
    r = getattr(sec, key, None)
    if r is None:
        if three_d:
            from .rod3d import fibers2d
            r = max((float(np.hypot(y, z).max()) for m, y, z, A in fibers2d(sec).groups
                     if not getattr(m, "is_contact", False)), default=0.0)
        else:
            lo, hi = sec.y_extent()
            r = float(max(-lo, hi))
        setattr(sec, key, r)
    return r


def self_contact(rod, sol, max_points=400):
    """Does the robot touch itself (curled round onto its own body, disks hitting each other)?
    Two cross-sections far apart along the robot (arc distance > pi (rho_i + rho_j), so that
    neighbours and ordinary bending do not count) whose centres are closer than rho_i + rho_j,
    rho = outer radius of the section (a circle around the centre line in 3-D: conservative for
    flat sections). The model has no contact forces, so results beyond this point are not
    physical. Returns (True, where) or (False, "")."""
    three = hasattr(sol, "r")
    P = np.asarray(sol.r, float) if three else np.column_stack([sol.x, sol.y])
    s = np.asarray(sol.s, float)
    if len(s) < 3 or not np.all(np.isfinite(P)):
        return False, ""
    idx = np.unique(np.append(np.arange(0, len(s), max(1, len(s) // max_points)), len(s) - 1))
    P, s = P[idx], s[idx]
    bounds = np.array([el.s1 for el in rod.elements])
    ie = np.minimum(np.searchsorted(bounds, s - 1e-9), len(rod.elements) - 1)
    rho = np.array([_outer_radius(rod.elements[i].section, three) for i in ie])
    D = np.linalg.norm(P[:, None, :] - P[None, :, :], axis=-1)
    R = rho[:, None] + rho[None, :]
    hit = (D < R) & (np.abs(s[:, None] - s[None, :]) > math.pi * R)
    if not hit.any():
        return False, ""
    pen = np.where(hit, R - D, -np.inf)
    i, j = np.unravel_index(int(np.argmax(pen)), pen.shape)
    i, j = min(i, j), max(i, j)
    return True, f"s={s[i]:.1f} mm touches s={s[j]:.1f} mm"


def run_sweep(rod, make_lc, values, ctx, load_name, load_unit, extra_checks=None, verbose=False,
              angle_sign=1.0):
    from . import progress as prog
    steps = []
    m0 = None
    values = list(values)
    for k, v in enumerate(values):
        prog.step(k, len(values), f"Load step {k + 1} of {len(values)}")
        lc = make_lc(v)
        sol = rod.solve(lc, m0_guess=m0)
        if not sol.ok:
            if verbose:
                print(f"  {load_name}={v:.3g} {load_unit}: no converged equilibrium ({sol.message}) - stopping sweep")
            break
        m0 = getattr(sol, "m0", None)
        a = evaluate(rod, sol, ctx)
        if extra_checks:
            for mode, (u, d) in extra_checks(v, sol).items():
                a.extra[mode] = (u, d)
        closed, where = contact_state(rod, sol)
        touch, twhere = self_contact(rod, sol)
        steps.append(StepResult(v, sol, a, angle_sign * sol.tip_angle_deg, sol.tip, closed, where, twhere))
        if verbose:
            gm, gu = a.governing()
            print(f"  {load_name}={v:8.3f} {load_unit}: angle={angle_sign*sol.tip_angle_deg:7.2f} deg, "
                  f"max util={gu:5.2f} ({gm})" + ("  [gap closed]" if closed else "")
                  + ("  [touches itself]" if touch else ""))
    prog.update(1.0)
    return SweepResult(load_name, load_unit, steps)


def _crossing(x, y, level=1.0):
    """First x where y crosses `level` (linear interpolation)."""
    for i in range(len(y)):
        if y[i] >= level:
            if i == 0:
                return x[0]
            x0, x1, y0, y1 = x[i - 1], x[i], y[i - 1], y[i]
            return x0 + (level - y0) * (x1 - x0) / (y1 - y0) if y1 != y0 else x1
    return None


def find_limits(sw: SweepResult, actuator_limit_value):
    """Determine which limit governs the usable bending range."""
    L = sw.loads
    A = sw.angles
    lim = {}
    if len(L) == 0:
        sw.limits = {"governing": None}
        return sw.limits
    for m, u in sw.util_curves().items():
        x = _crossing(L, u)
        if x is not None:
            idx = np.searchsorted(L, x)
            mu = sw.steps[min(idx, len(L) - 1)].assess.max_util().get(m, (0, 0, ""))
            lim[m] = dict(load=x, angle=float(np.interp(x, L, A)), where=mu[2],
                          s=mu[1], label=MODE_LABEL.get(m, m), kind="failure")
    closed = [s.load for s in sw.steps if s.contact]
    if closed:
        i = next(i for i, s in enumerate(sw.steps) if s.contact)
        x = L[i] if i == 0 else 0.5 * (L[i - 1] + L[i])
        lim["contact"] = dict(load=x, angle=float(np.interp(x, L, A)), where=sw.steps[i].contact_where,
                              label="Gap closure (notches/disks touch)", kind="geometry")
    touch = [i for i, s in enumerate(sw.steps) if getattr(s, "self_contact", "")]
    if touch:
        i = touch[0]
        x = L[i] if i == 0 else 0.5 * (L[i - 1] + L[i])
        lim["self_contact"] = dict(load=x, angle=float(np.interp(x, L, A)), where=sw.steps[i].self_contact,
                                   label="Self-contact (the robot touches itself; no contact forces beyond)",
                                   kind="geometry")
    lim["actuator"] = dict(load=L[-1], angle=float(A[-1]), where="end of sweep",
                           label=f"Max {sw.load_name} simulated ({actuator_limit_value:g} {sw.load_unit})",
                           kind="actuator")
    gov = min(lim, key=lambda k: (lim[k]["load"], 0 if lim[k]["kind"] != "actuator" else 1))
    lim["governing"] = gov
    sw.limits = lim
    return lim


def interp_load_for_angle(sw: SweepResult, target_deg):
    A = np.abs(sw.angles)
    if target_deg > A.max():
        return None
    for i in range(1, len(A)):
        if A[i] >= target_deg:
            return float(np.interp(target_deg, A[i - 1:i + 1], sw.loads[i - 1:i + 1]))
    return float(sw.loads[0])
