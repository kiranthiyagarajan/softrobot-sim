"""Load sweeps for a PartModel built from a sliced / CAD file."""
from __future__ import annotations

import math

import numpy as np

from .rod import LoadCase, Tendon
from .analysis import run_sweep, find_limits
from .pneumatic import PneumaticAnalysis


class PartStudy:
    def __init__(self, pm):
        self.pm = pm
        self.pneu = PneumaticAnalysis(pm) if pm.type == "pneumatic" else None
        ld = pm.cfg["loads"]
        self.tip_force = tuple(ld.get("tip_force", [0.0, 0.0]))
        self.gravity = (0.0, -9.81) if ld.get("gravity", False) else None
        tc = pm.cfg["tendons"]
        self.mu = float(tc.get("friction_mu", 0.0))
        self.r_default = float(tc.get("offset", 0.0)) if "offset" in tc else None
        if pm.type == "tdcr" and pm.active is None:
            if self.r_default is None:
                raise ValueError("No tendon lumen found and [tendons] offset not given.")
            for el in pm.elements:
                el.meta["tendon_y"] = [self.r_default]

    # ---------------------------------------------------------------- load cases
    def load_case(self, v, tip_force=None):
        tf = self.tip_force if tip_force is None else tip_force
        if self.pm.type == "tdcr":
            tend = [Tendon(v, self.r_default or 0.0, self.mu)]
            pre = float(self.pm.cfg["tendons"].get("antagonist_pretension", 0.0))
            if pre > 0 and self.pm.antagonist is not None:
                tend.append(Tendon(pre, 0.0, self.mu))
            return LoadCase(tendons=tend, tip_force=tf, gravity=self.gravity)
        return LoadCase(pressure=v / 1000.0, tip_force=tf, gravity=self.gravity)   # kPa -> MPa

    # ---------------------------------------------------------------- extra checks
    def _extra(self, v, sol):
        out = {}
        pm = self.pm
        if pm.type == "tdcr":
            tc = pm.cfg["tendons"]
            Ft = sol.tendon_force[-1] if len(sol.tendon_force) else v
            t_a = float(tc.get("tip_anchor_thickness", 2.0))
            dk = float(tc.get("knot_diameter", 2.0))
            mat = pm.soft
            tau = Ft / (math.pi * dk * t_a)
            cap = 0.6 * (mat.strength_z if pm.ctx.layer_normal[0] > 0.5 else mat.uts)
            out["anchor_pullout"] = (tau / cap, f"knot/crimp {dk:.1f} mm through {t_a:.1f} mm of "
                                                f"{mat.name}, tau {tau:.2f} MPa")
            out["tendon_cutting"] = self._tendon_cutting(sol)
        else:
            out.update(self.pneu.checks(v / 1000.0, sol))
        return out

    def _tendon_cutting(self, sol):
        """Contact pressure of the tendon on lumen walls / hole exits next to gaps."""
        pm = self.pm
        if pm.active is None:
            return (0.0, "")
        lum = pm.active.mask
        present = lum.any(axis=(1, 2))
        area = (lum * pm.cell[None]).sum(axis=(1, 2))
        d = 2 * math.sqrt(max(np.median(area[present]), 1e-6) / math.pi)
        th = np.interp(pm.s_edges, sol.s, sol.theta)
        F = np.interp(0.5 * (pm.s_edges[1:] + pm.s_edges[:-1]), sol.s_mid, sol.tendon_force) \
            if len(sol.s_mid) else np.zeros(len(pm.thick))
        best = (0.0, "")
        cap = 0.3 * pm.soft.uts
        ns = len(pm.thick)
        k = 0
        while k < ns:
            if present[k]:
                kap = abs(th[k + 1] - th[k]) / pm.thick[k]
                q = F[k] * kap / d
                if q / cap > best[0]:
                    best = (q / cap, f"inside lumen at s={pm.s_edges[k]:.1f} mm, p={q:.2f} MPa")
                k += 1
            else:
                j = k
                while j < ns and not present[j]:
                    j += 1
                dth = abs(th[j] - th[k])                     # angle the tendon turns over the gap
                t_b = max(2 * pm.line_w, 1.0)
                q = F[min(j, ns - 1)] * dth / (d * t_b)
                if q / cap > best[0]:
                    best = (q / cap, f"hole exit at gap s={pm.s_edges[k]:.1f}-{pm.s_edges[j]:.1f} mm, "
                                     f"p={q:.2f} MPa")
                k = j
        return best

    # ---------------------------------------------------------------- sweeps
    def sweep(self, max_load=None, steps=None, verbose=False):
        pm = self.pm
        ld = pm.cfg["loads"]
        n = int(steps or ld.get("steps", 25))
        if pm.type == "tdcr":
            vmax = float(max_load or pm.cfg["tendons"].get("max_force", 30.0))
            name, unit = "tendon force", "N"
        else:
            vmax = float(max_load or pm.cfg["pneumatic"].get("max_pressure_kPa", 100.0))
            name, unit = "pressure", "kPa"
        vals = np.linspace(0.0, vmax, n + 1)
        # report pneumatic bending (away from the chambers, toward the base) as a positive angle
        sign = 1.0 if pm.type == "tdcr" else -1.0
        sw = run_sweep(pm.rod, self.load_case, vals, pm.ctx, name, unit, extra_checks=self._extra,
                       verbose=verbose, angle_sign=sign)
        find_limits(sw, vmax)
        sw.warnings = list(pm.warnings)
        return sw

    def tip_stiffness(self, v, dF=0.05):
        s0 = self.pm.rod.solve(self.load_case(v))
        th = s0.theta[-1]
        nvec = np.array([-math.sin(th), math.cos(th)])
        s1 = self.pm.rod.solve(self.load_case(v, tip_force=tuple(dF * nvec)), m0_guess=getattr(s0, "m0", None))
        d = float(np.dot(s1.tip - s0.tip, nvec))
        return dF / d if d > 1e-12 else float("nan")

    def blocked_force(self, v):
        """Force normal to the straight axis at the tip that keeps the tip on the axis."""
        from scipy.optimize import brentq
        th0 = self.pm.rod.theta0
        nvec = np.array([-math.sin(th0), math.cos(th0)])
        free = self.pm.rod.solve(self.load_case(v))
        dev = float(np.dot(free.tip, nvec))
        if abs(dev) < 1e-9:
            return 0.0
        sgn = -np.sign(dev)

        def f(F):
            s = self.pm.rod.solve(self.load_case(v, tip_force=tuple(sgn * F * nvec)))
            return float(np.dot(s.tip, nvec)) if s.ok else float("nan")
        hi = 0.1
        for _ in range(30):
            r = f(hi)
            if math.isfinite(r) and np.sign(r) != np.sign(dev):
                return brentq(f, 0.0, hi, xtol=1e-4)
            hi *= 2
        return float("nan")
