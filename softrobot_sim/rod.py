"""
Planar, extensible Kirchhoff (Cosserat) rod with arbitrary nonlinear,
multi-material cross-sections that change along the length.

Loads
-----
* tendons:  tension F at body offset y (parallel routing, anchored at the tip),
            with capstan friction F(s) = F_in * exp(-mu * wrap_angle(s)).
            A tendon is a *follower* load: it compresses the body (N -= F) and
            bends it (M += F*y), which is exact for a cut through body+tendon.
* pressure: a pressurised cavity cut by the section pushes the tip cap outward:
            N += p*A_cav, M -= p*A_cav*y_cav (also a follower load).
* tip force / tip moment in global coordinates, and self-weight (gravity).

The global internal force n(s) is known in closed form (tip force + weight
beyond s), and the external moment m(s) is integrated from the base, so only
the base moment is unknown: a 1-D shooting problem.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from .section import Section


@dataclass
class Element:
    s0: float
    s1: float
    section: Section
    kind: str = "body"
    meta: dict = field(default_factory=dict)

    @property
    def length(self):
        return self.s1 - self.s0


@dataclass
class Tendon:
    force: float           # tension at the actuation (base) end [N]
    y: float               # offset in bending direction [mm]
    mu: float = 0.0        # friction coefficient along guides


@dataclass
class LoadCase:
    tendons: list = field(default_factory=list)
    pressure: float = 0.0                 # MPa (1 kPa = 0.001 MPa)
    tip_force: tuple = (0.0, 0.0)          # global N
    tip_moment: float = 0.0                # N*mm
    gravity: tuple | None = None           # global acceleration vector in m/s^2, e.g. (0, -9.81)


@dataclass
class RodSolution:
    ok: bool
    s: np.ndarray
    x: np.ndarray
    y: np.ndarray
    theta: np.ndarray
    # step-midpoint quantities
    s_mid: np.ndarray
    elem: np.ndarray
    eps0: np.ndarray
    kappa: np.ndarray
    N: np.ndarray
    M: np.ndarray
    V: np.ndarray
    phi: np.ndarray
    tendon_force: np.ndarray       # tension of the first tendon along s
    message: str = ""

    @property
    def tip_angle_deg(self):
        return math.degrees(self.theta[-1] - self.theta[0])

    @property
    def tip(self):
        return np.array([self.x[-1], self.y[-1]])


class Rod:
    def __init__(self, elements: list[Element], base_angle_deg=90.0, ds_max=0.5):
        self.elements = elements
        self.length = elements[-1].s1
        self.theta0 = math.radians(base_angle_deg)
        steps = []
        for i, el in enumerate(elements):
            n = max(1, int(math.ceil(el.length / ds_max)))
            h = el.length / n
            for j in range(n):
                steps.append((i, el.s0 + j * h, h))
        self.steps = steps
        # cumulative mass from s to tip (kg), at step starts and tip
        m_el = np.array([el.section.mass_per_len * el.length for el in elements])
        self._mass_after = {}
        tail = np.concatenate([np.cumsum(m_el[::-1])[::-1], [0.0]])  # mass from element i start to tip
        self._el_tail = tail
        self._el_mpl = np.array([el.section.mass_per_len for el in elements])

    def mass_beyond(self, i_el, s):
        el = self.elements[i_el]
        return self._el_tail[i_el + 1] + self._el_mpl[i_el] * (el.s1 - s)

    # ------------------------------------------------------------------ loads
    @staticmethod
    def follower(el: Element, lc: LoadCase, phi: float):
        Nf = Mf = 0.0
        F1 = 0.0
        ty = el.meta.get("tendon_y")
        for t_i, t in enumerate(lc.tendons):
            F = t.force * math.exp(-t.mu * phi) if t.mu else t.force
            if t_i == 0:
                F1 = F
            y = ty[t_i] if (ty is not None and t_i < len(ty)) else t.y
            Nf -= F
            Mf += F * y
        if lc.pressure:
            A = el.meta.get("p_area", el.section.cavity_area)
            if A > 0:
                p = max(0.0, lc.pressure - el.meta.get("p_offset", 0.0))
                y = el.meta.get("p_y", el.section.cavity_y)
                Nf += p * A
                Mf -= p * A * y
            # pressure transmitted through contacting walls (PneuNet gaps)
            for (A, y, off) in el.meta.get("p_extra", ()):
                p = max(0.0, lc.pressure - off)
                Nf += p * A
                Mf -= p * A * y
        return Nf, Mf, F1

    # ------------------------------------------------------------- integration
    def _integrate(self, lc: LoadCase, m0: float, record=False):
        fx, fy = lc.tip_force
        g = lc.gravity
        x = y = 0.0
        th = self.theta0
        m = m0
        phi = 0.0
        guesses = {}
        ok_all = True
        rec = [] if record else None

        def deriv(i_el, s, x, y, th, m, phi):
            el = self.elements[i_el]
            if g is not None:
                mb = self.mass_beyond(i_el, s)
                ngx, ngy = fx + mb * g[0], fy + mb * g[1]
            else:
                ngx, ngy = fx, fy
            c, sn = math.cos(th), math.sin(th)
            Nf, Mf, F1 = self.follower(el, lc, phi)
            N = ngx * c + ngy * sn + Nf
            M = m + Mf
            sec = el.section
            e0, k, ok = sec.solve(N, M, guesses.get(id(sec), guesses.get("last")))
            if ok:
                guesses[id(sec)] = (e0, k)
                guesses["last"] = (e0, k)
            dx, dy = (1 + e0) * c, (1 + e0) * sn
            dm = -(dx * ngy - dy * ngx)
            V = -ngx * sn + ngy * c
            return (dx, dy, k, dm, abs(k)), (e0, k, N, M, V, F1), ok

        xs, ys, ths, ss = [x], [y], [th], [0.0]
        for (i_el, s, h) in self.steps:
            d1, _, ok1 = deriv(i_el, s, x, y, th, m, phi)
            xm, ym, tm, mm, pm = (x + 0.5 * h * d1[0], y + 0.5 * h * d1[1], th + 0.5 * h * d1[2],
                                  m + 0.5 * h * d1[3], phi + 0.5 * h * d1[4])
            d2, info, ok2 = deriv(i_el, s + 0.5 * h, xm, ym, tm, mm, pm)
            if not (ok1 and ok2):
                ok_all = False
            x += h * d2[0]; y += h * d2[1]; th += h * d2[2]; m += h * d2[3]; phi += h * d2[4]
            if record:
                rec.append((s + 0.5 * h, i_el) + info + (pm,))
                xs.append(x); ys.append(y); ths.append(th); ss.append(s + h)
            if not math.isfinite(th) or abs(th - self.theta0) > 50:
                ok_all = False
                break
        if not record:
            return m, ok_all
        r = np.array(rec, dtype=float) if rec else np.zeros((0, 9))
        sol = RodSolution(
            ok=ok_all, s=np.array(ss), x=np.array(xs), y=np.array(ys), theta=np.array(ths),
            s_mid=r[:, 0], elem=r[:, 1].astype(int), eps0=r[:, 2], kappa=r[:, 3],
            N=r[:, 4], M=r[:, 5], V=r[:, 6], tendon_force=r[:, 7], phi=r[:, 8])
        return m, sol

    # ----------------------------------------------------------------- solve
    def solve(self, lc: LoadCase, m0_guess: float | None = None) -> RodSolution:
        needs_shoot = (lc.tip_force[0] != 0 or lc.tip_force[1] != 0) or lc.gravity is not None
        if not needs_shoot:
            _, sol = self._integrate(lc, lc.tip_moment, record=True)
            sol.m0 = lc.tip_moment
            return sol
        if m0_guess is None:
            m0_guess = self._straight_m0(lc)
        target = lc.tip_moment

        def res(m0):
            mL, ok = self._integrate(lc, m0)
            return (mL - target) if ok else float("nan")

        scale = max(abs(m0_guess), 1.0)
        tol = 1e-7 * scale + 1e-9
        a, ra = m0_guess, res(m0_guess)
        b = a + 1e-3 * scale + 1e-3
        rb = res(b)
        converged = False
        for _ in range(40):
            if not (math.isfinite(ra) and math.isfinite(rb)):
                break
            if abs(rb) < tol:
                converged = True
                break
            if rb == ra:
                break
            c = b - rb * (b - a) / (rb - ra)
            # damp large jumps
            if abs(c - b) > 2 * scale:
                c = b + math.copysign(2 * scale, c - b)
            a, ra = b, rb
            b, rb = c, res(c)
        if not converged:
            # bracketing fallback
            from scipy.optimize import brentq
            lo, hi = m0_guess - scale, m0_guess + scale
            rlo, rhi = res(lo), res(hi)
            k = 0
            while (not (math.isfinite(rlo) and math.isfinite(rhi)) or rlo * rhi > 0) and k < 12:
                lo, hi = m0_guess - scale * 2 ** k, m0_guess + scale * 2 ** k
                rlo, rhi = res(lo), res(hi)
                k += 1
            if math.isfinite(rlo) and math.isfinite(rhi) and rlo * rhi <= 0:
                b = brentq(res, lo, hi, xtol=tol)
                converged = True
        _, sol = self._integrate(lc, b, record=True)
        sol.m0 = b
        if not converged:
            sol.ok = False
            sol.message = "shooting did not converge (load beyond structural capacity?)"
        return sol

    def _straight_m0(self, lc: LoadCase):
        """Base moment for the undeformed straight configuration."""
        c, sn = math.cos(self.theta0), math.sin(self.theta0)
        L = self.length
        fx, fy = lc.tip_force
        m0 = lc.tip_moment + L * (c * fy - sn * fx)
        if lc.gravity is not None:
            for el in self.elements:
                sm = 0.5 * (el.s0 + el.s1)
                w = el.section.mass_per_len * el.length
                m0 += sm * (c * w * lc.gravity[1] - sn * w * lc.gravity[0])
        return m0
