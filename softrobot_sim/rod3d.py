"""
Spatial (3-D), extensible Kirchhoff rod: bending about both section axes, torsion, multiple
tendons at any position in the section, tendons that end part-way (multi-segment robots),
tip force / moment in any direction, gravity in any direction and chamber pressure.

It generalises the planar solver in rod.py and uses the same sections, the same follower-load
formulation and the same sign conventions, so in-plane problems give the planar answer.

Frames and conventions
----------------------
Body frame d1, d2, d3 (d3 = tangent). Section coordinates: y along d1, z along d2. The base
frame for base_angle = 90 deg is d3 = +Y_global, d1 = -X_global, d2 = +Z_global, so a tendon at
+y bends the robot in the global X-Y plane exactly as in rod.py.

Curvature u = (u1, u2, u3) per undeformed length: R' = R [u]x, r' = (1 + eps0) d3.
Fibre strain:   e = eps0 + u1 z - u2 y        (u2 is the planar kappa)
Section moment: m1 = sum(sigma A z), m2 = -sum(sigma A y)   (m2 is the planar M)
Torsion:        u3 = m3 / GJ (linear; GJ estimated from the section, see torsion_stiffness()).

Loads (cut through body + tendons, as in rod.py)
------------------------------------------------
n_ext(s) = tip force + gravity * (mass beyond s)            (global, closed form)
m_ext'(s) = -r'(s) x n_ext(s)                                (integrated from the base)
body:  N  = d3 . n_ext - sum(F_i) + p A_cav
       M  = R^T m_ext + sum(F_i e3 x p_i) - p A_cav e3 x p_cav     (body frame)
A tendon only enters the cut for s < s_end (where it is anchored), which models multi-segment
robots. With a tip force or gravity the base moment (3 unknowns) is found by shooting.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from types import SimpleNamespace

import numpy as np

from .rod import Element
from .section import Section

E3 = np.array([0.0, 0.0, 1.0])


# ---------------------------------------------------------------------- loads
@dataclass
class Tendon3D:
    force: float                  # tension at the actuation (base) end [N]
    y: float                      # position in the section [mm]
    z: float = 0.0
    mu: float = 0.0               # capstan friction coefficient
    s_end: float | None = None    # anchor (termination) arc length; None = robot tip
    name: str = ""


@dataclass
class LoadCase3D:
    tendons: list = field(default_factory=list)
    pressure: float = 0.0                       # MPa
    tip_force: tuple = (0.0, 0.0, 0.0)          # global N
    tip_moment: tuple = (0.0, 0.0, 0.0)         # global N mm
    gravity: tuple | None = None                # global m/s^2, e.g. (0, -9.81, 0)


# ---------------------------------------------------------------------- 2-D fibre sections
def shear_modulus(mat):
    """Small-strain shear modulus: incompressible for TPU (E/3), nu = 0.35 for rigid plastics."""
    E = mat.initial_modulus()
    if getattr(mat, "is_hyperelastic", False) or getattr(mat, "family", "") == "TPU":
        return E / 3.0
    return E / (2.0 * 1.35)


class Fibers2D:
    """Coarse 2-D fibre grid of a Section (needed for bending about two axes)."""

    def __init__(self, sec: Section, max_cells=80, budget=700):
        """Grid of about span/max_cells, coarsened per material group so that no group has more
        than ~budget fibres (big, stiff regions such as PLA disks need few)."""
        Y, Z = np.asarray(sec.Y, float), np.asarray(sec.Z, float)
        cell = np.broadcast_to(np.asarray(sec.cell, float), Y.shape)
        span = max(np.ptp(Y), np.ptp(Z), 1e-6)
        h0 = max(float(sec.bin_h), span / max_cells)
        Yf, Zf, cf = Y.ravel(), Z.ravel(), cell.ravel()
        self.groups = []                       # (material, y, z, A)
        Es = [f.material.initial_modulus() for f in sec.fibers if not f.is_contact]
        E_soft = min([e for e in Es if e > 0], default=1.0)
        for f in sec.fibers:
            w = np.asarray(f.frac_map, float).ravel() * cf
            coarse = f.is_contact or f.material.initial_modulus() > 10 * E_soft
            h = max(h0, math.sqrt(w.sum() / budget)) if coarse else h0
            iy = np.floor((Yf - Yf.min()) / h).astype(int)
            iz = np.floor((Zf - Zf.min()) / h).astype(int)
            key = iy * (iz.max() + 1) + iz
            nk = int(key.max()) + 1
            A = np.bincount(key, weights=w, minlength=nk)
            keep = A > 1e-12
            if not keep.any():
                continue
            y = np.bincount(key, weights=w * Yf, minlength=nk)[keep] / A[keep]
            z = np.bincount(key, weights=w * Zf, minlength=nk)[keep] / A[keep]
            self.groups.append((f.material, y, z, A[keep]))
        cav = np.asarray(sec.cavity_mask, bool).ravel()
        self.cavity_area = float((cav * cf).sum())
        self.cavity_y = float(Yf[cav].mean()) if self.cavity_area > 0 else 0.0
        self.cavity_z = float(Zf[cav].mean()) if self.cavity_area > 0 else 0.0
        solid = [(m, y, z, A) for (m, y, z, A) in self.groups if not getattr(m, "is_contact", False)]
        EA = sum(m.initial_modulus() * A.sum() for m, y, z, A in solid)
        self.EA0 = EA
        self.y_c = sum(m.initial_modulus() * (A * y).sum() for m, y, z, A in solid) / EA if EA > 0 else 0.0
        self.z_c = sum(m.initial_modulus() * (A * z).sum() for m, y, z, A in solid) / EA if EA > 0 else 0.0
        self.EIy = sum(m.initial_modulus() * (A * (y - self.y_c) ** 2).sum() for m, y, z, A in solid)
        self.EIz = sum(m.initial_modulus() * (A * (z - self.z_c) ** 2).sum() for m, y, z, A in solid)
        self.GJ = self.torsion_stiffness(solid)
        ext = np.concatenate([np.hypot(y, z) for _, y, z, _ in self.groups]) if self.groups else np.zeros(1)
        self.h = max(float(ext.max()), 1e-6)

    @staticmethod
    def torsion_stiffness(solid):
        """GJ estimate. J = min(Ip, A^4 / (4 pi^2 Ip)) on the shear-modulus-weighted section:
        exact for solid circles and circular tubes, Saint-Venant's estimate (within ~10 %) for
        compact solid sections such as rectangles."""
        GA = sum(shear_modulus(m) * A.sum() for m, y, z, A in solid)
        if GA <= 0:
            return 0.0
        Aall = sum(A.sum() for m, y, z, A in solid)
        Gref = GA / Aall
        yc = sum(shear_modulus(m) * (A * y).sum() for m, y, z, A in solid) / GA
        zc = sum(shear_modulus(m) * (A * z).sum() for m, y, z, A in solid) / GA
        Ip = sum(shear_modulus(m) / Gref * (A * ((y - yc) ** 2 + (z - zc) ** 2)).sum() for m, y, z, A in solid)
        AG = GA / Gref
        J = min(Ip, AG ** 4 / (4 * math.pi ** 2 * Ip)) if Ip > 0 else 0.0
        return Gref * J

    @property
    def packed(self):
        """Fibres grouped by material, with P = [1, z, -y] per fibre: (N, m1, m2) = P @ (sigma A) and
        K = (P tA) @ P^T are the same sums as fibre-by-fibre loops, in two small matrix products."""
        pk = self.__dict__.get("_pack")
        if pk is None:
            groups = {}
            for mat, y, z, A in self.groups:
                g = groups.setdefault(id(mat), [mat, [], [], []])
                g[1].append(y); g[2].append(z); g[3].append(A)
            pk = []
            for mat, ys, zs, As in groups.values():
                y, z, A = np.concatenate(ys), np.concatenate(zs), np.concatenate(As)
                pk.append((mat, y, z, A, np.vstack([np.ones_like(y), z, -y])))
            self._pack = pk
        return pk

    def resultants(self, e0, u1, u2):
        F = np.zeros(3)
        K = np.zeros((3, 3))
        for mat, y, z, A, P in self.packed:
            s, t = mat.stress_tangent(e0 + u1 * z - u2 * y)
            F += P @ (s * A)
            K += (P * (t * A)) @ P.T
        return F, K

    def solve(self, target, x0=None, maxit=60):
        """(eps0, u1, u2) such that (N, m1, m2) = target. Returns (x, ok)."""
        target = np.asarray(target, float)
        if x0 is None:
            u1 = target[1] / self.EIz if self.EIz > 0 else 0.0
            u2 = target[2] / self.EIy if self.EIy > 0 else 0.0
            e = target[0] / self.EA0 if self.EA0 > 0 else 0.0
            x0 = (e - u1 * self.z_c + u2 * self.y_c, u1, u2)
        x = np.array(x0, float)
        sc = np.array([max(abs(target[0]), 1e-6 * self.EA0, 1e-9),
                       max(abs(target[1]), abs(target[2]), 1e-6 * max(self.EIy, self.EIz) / self.h, 1e-9)])
        scale = np.array([sc[0], sc[1], sc[1]])
        F, K = self.resultants(*x)
        r = (F - target) / scale
        for _ in range(maxit):
            if np.max(np.abs(r)) < 1e-8:
                return x, True
            try:
                dx = np.linalg.solve(K, -(F - target))
            except np.linalg.LinAlgError:
                break
            de = abs(dx[0]) + (abs(dx[1]) + abs(dx[2])) * self.h
            if de > 0.08:
                dx *= 0.08 / de
            a, n0 = 1.0, np.linalg.norm(r)
            for _ls in range(12):
                x1 = x + a * dx
                F1, K1 = self.resultants(*x1)
                r1 = (F1 - target) / scale
                if np.linalg.norm(r1) < n0 * (1 - 1e-4 * a) or a < 1e-3:
                    break
                a *= 0.5
            x, F, K, r = x1, F1, K1, r1
        if np.max(np.abs(r)) < 1e-5:
            return x, True
        from scipy.optimize import root                       # kinks (gap closure, yield)
        rr = root(lambda v: (self.resultants(*v)[0] - target) / scale, x, method="hybr")
        if rr.success and np.max(np.abs(rr.fun)) < 1e-5:
            return rr.x, True
        return x, False


def fibers2d(sec: Section) -> Fibers2D:
    f = getattr(sec, "_fibers2d", None)
    if f is None:
        f = Fibers2D(sec)
        sec._fibers2d = f
    return f


# ---------------------------------------------------------------------- rotations
def hat(u):
    return np.array([[0.0, -u[2], u[1]], [u[2], 0.0, -u[0]], [-u[1], u[0], 0.0]])


def expm_so3(w):
    """Rodrigues: exp([w]x)."""
    th = math.sqrt(w[0] * w[0] + w[1] * w[1] + w[2] * w[2])
    W = hat(w)
    if th < 1e-9:
        return np.eye(3) + W + 0.5 * W @ W
    return np.eye(3) + math.sin(th) / th * W + (1 - math.cos(th)) / th ** 2 * (W @ W)


def base_frame(base_angle_deg=90.0):
    """Columns d1, d2, d3; the planar rod's frame embedded in 3-D (bending plane = global X-Y)."""
    t = math.radians(base_angle_deg)
    d3 = np.array([math.cos(t), math.sin(t), 0.0])
    d1 = np.array([-math.sin(t), math.cos(t), 0.0])
    d2 = np.array([0.0, 0.0, 1.0])
    return np.column_stack([d1, d2, d3])


# ---------------------------------------------------------------------- solution
@dataclass
class Rod3DSolution:
    ok: bool
    s: np.ndarray
    r: np.ndarray            # (n, 3) centreline
    R: np.ndarray            # (n, 3, 3) frames (columns d1 d2 d3)
    s_mid: np.ndarray
    elem: np.ndarray
    eps0: np.ndarray
    u: np.ndarray            # (m, 3) curvature / twist per undeformed length
    N: np.ndarray
    M: np.ndarray            # (m, 3) body-frame section moment (m1, m2, torque)
    V: np.ndarray            # (m, 2) body-frame shear force
    tendon_force: np.ndarray  # (m, n_tendons) local tension
    phi: np.ndarray          # (m, n_tendons) wrap angle
    message: str = ""
    m0: np.ndarray = None

    @property
    def tip(self):
        return self.r[-1]

    @property
    def tip_direction(self):
        return self.R[-1][:, 2]

    @property
    def tip_angle_deg(self):
        """Bend angle as in the planar solver: tangent rotation accumulated along the robot,
        measured in the plane of the base-to-tip bending direction (can exceed 180 deg; equals
        the planar tip angle for in-plane bending)."""
        if len(self.s_mid) == 0:
            return 0.0
        R0 = self.R[0]
        a = math.radians(self.bend_direction_deg)
        axis = R0 @ np.array([-math.sin(a), math.cos(a), 0.0])   # rotation axis for bending toward a
        # rotation of d3 about that axis, unwrapped along s
        d3 = self.R[:, :, 2]
        e1 = R0[:, 2]
        e2 = np.cross(axis, e1)
        ang = np.unwrap(np.arctan2(d3 @ e2, d3 @ e1))
        return math.degrees(abs(ang[-1] - ang[0]))

    @property
    def tangent_angle_deg(self):
        """Angle between base and tip tangents (0..180 deg)."""
        c = float(np.clip(self.R[0][:, 2] @ self.R[-1][:, 2], -1.0, 1.0))
        return math.degrees(math.acos(c))

    @property
    def bend_direction_deg(self):
        """Direction of the tip displacement around the base axis, in the base section frame
        (0 deg = +y, 90 deg = +z)."""
        d = self.r[-1] - self.r[0]
        R0 = self.R[0]
        return math.degrees(math.atan2(d @ R0[:, 1], d @ R0[:, 0])) if np.hypot(d @ R0[:, 0], d @ R0[:, 1]) > 1e-9 else 0.0

    # ---- projection onto the bending plane (planar-solver-compatible fields for reports / plots)
    def _plane(self):
        R0 = self.R[0]
        a = math.radians(self.bend_direction_deg)
        b = R0 @ np.array([math.cos(a), math.sin(a), 0.0])          # bending direction (body +y at a=0)
        t0 = R0[:, 2]
        th0 = math.atan2(t0[1], t0[0])                               # base angle in the global X-Y plane
        return b, t0, th0

    @property
    def x(self):
        b, t0, th0 = self._plane()
        d = self.r - self.r[0]
        return self.r[0, 0] + math.cos(th0) * (d @ t0) - math.sin(th0) * (d @ b)

    @property
    def y(self):
        b, t0, th0 = self._plane()
        d = self.r - self.r[0]
        return self.r[0, 1] + math.sin(th0) * (d @ t0) + math.cos(th0) * (d @ b)

    @property
    def theta(self):
        b, t0, th0 = self._plane()
        d3 = self.R[:, :, 2]
        return th0 + np.unwrap(np.arctan2(d3 @ b, d3 @ t0))

    @property
    def kappa(self):
        """Bending curvature magnitude (about the local resultant axis)."""
        return np.hypot(self.u[:, 0], self.u[:, 1])

    @property
    def twist_deg(self):
        if len(self.s_mid) < 2:
            return 0.0
        u3, s = self.u[:, 2], self.s_mid           # trapezoid rule (np.trapz is gone in new numpy)
        return math.degrees(float(np.sum(0.5 * (u3[1:] + u3[:-1]) * np.diff(s))))


# ---------------------------------------------------------------------- rod
class Rod3D:
    def __init__(self, elements: list[Element], base_angle_deg=90.0, ds_max=0.5, base_frame_matrix=None):
        self.elements = elements
        self.length = elements[-1].s1
        self.R0 = np.array(base_frame_matrix, float) if base_frame_matrix is not None else base_frame(base_angle_deg)
        self.theta0 = math.radians(base_angle_deg)
        steps = []
        for i, el in enumerate(elements):
            n = max(1, int(math.ceil(el.length / ds_max)))
            h = el.length / n
            for j in range(n):
                steps.append((i, el.s0 + j * h, h))
        self.steps = steps
        m_el = np.array([el.section.mass_per_len * el.length for el in elements])
        self._el_tail = np.concatenate([np.cumsum(m_el[::-1])[::-1], [0.0]])
        self._el_mpl = np.array([el.section.mass_per_len for el in elements])
        for el in elements:
            fibers2d(el.section)

    @classmethod
    def from_planar(cls, rod, ds_max=None):
        """Same elements as a planar rod.Rod."""
        ds = ds_max or max(h for _, _, h in rod.steps)
        return cls(rod.elements, math.degrees(rod.theta0), ds_max=ds)

    def mass_beyond(self, i_el, s):
        el = self.elements[i_el]
        return self._el_tail[i_el + 1] + self._el_mpl[i_el] * (el.s1 - s)

    # ------------------------------------------------------------------ loads
    def follower(self, el, s, lc: LoadCase3D, phi):
        """Body-frame axial force and moment of tendons / pressure acting on the cut at s."""
        Nf = 0.0
        Mf = np.zeros(3)
        F = np.zeros(len(lc.tendons))
        tpos = el.meta.get("tendon_yz")
        for k, t in enumerate(lc.tendons):
            if t.s_end is not None and s >= t.s_end - 1e-9:
                continue
            Fk = t.force * math.exp(-t.mu * phi[k]) if t.mu else t.force
            F[k] = Fk
            y, z = (tpos[k] if (tpos is not None and k < len(tpos)) else (t.y, t.z))
            Nf -= Fk
            Mf += Fk * np.array([-z, y, 0.0])                  # F (e3 x p)
        if lc.pressure:
            f2 = fibers2d(el.section)
            A = el.meta.get("p_area", f2.cavity_area)
            if A > 0:
                p = max(0.0, lc.pressure - el.meta.get("p_offset", 0.0))
                y = el.meta.get("p_y", f2.cavity_y)
                z = el.meta.get("p_z", f2.cavity_z)
                Nf += p * A
                Mf += p * A * np.array([z, -y, 0.0])           # -p A (e3 x p_cav)
        return Nf, Mf, F

    # ------------------------------------------------------------------ integration
    def _integrate(self, lc: LoadCase3D, m0, record=False):
        ft = np.asarray(lc.tip_force, float)
        g = None if lc.gravity is None else np.asarray(lc.gravity, float)
        nt = len(lc.tendons)
        r = np.zeros(3)
        R = self.R0.copy()
        m = np.asarray(m0, float).copy()
        phi = np.zeros(nt)
        guess = {}
        ok_all = True
        rec = [] if record else None

        def deriv(i_el, s, r, R, m, phi):
            el = self.elements[i_el]
            n = ft + (g * self.mass_beyond(i_el, s) if g is not None else 0.0)
            d3 = R[:, 2]
            Nf, Mf, F = self.follower(el, s, lc, phi)
            Mb = R.T @ m + Mf
            N = float(d3 @ n) + Nf
            f2 = fibers2d(el.section)
            x, ok = f2.solve((N, Mb[0], Mb[1]), guess.get(id(f2), guess.get("last")))
            if ok:
                guess[id(f2)] = x
                guess["last"] = x
            e0, u1, u2 = x
            u3 = Mb[2] / f2.GJ if f2.GJ > 0 else 0.0
            u = np.array([u1, u2, u3])
            dr = (1.0 + e0) * d3
            dm = np.array([dr[2] * n[1] - dr[1] * n[2], dr[0] * n[2] - dr[2] * n[0],   # -(dr x n)
                           dr[1] * n[0] - dr[0] * n[1]])
            kb = math.hypot(u1, u2)
            Vb = R.T @ n
            info = (e0, u, N, np.array([Mb[0], Mb[1], Mb[2]]), Vb[:2], F)
            return dr, u, dm, np.full(nt, kb), info, ok

        rs, Rs, ss = [r.copy()], [R.copy()], [0.0]
        for (i_el, s, h) in self.steps:
            dr1, u1_, dm1, dp1, _, ok1 = deriv(i_el, s, r, R, m, phi)
            Rm = R @ expm_so3(0.5 * h * u1_)
            dr2, u2_, dm2, dp2, info, ok2 = deriv(i_el, s + 0.5 * h, r + 0.5 * h * dr1, Rm, m + 0.5 * h * dm1,
                                                  phi + 0.5 * h * dp1)
            if not (ok1 and ok2):
                ok_all = False
            pm = phi + 0.5 * h * dp1
            r = r + h * dr2
            R = R @ expm_so3(h * u2_)
            m = m + h * dm2
            phi = phi + h * dp2
            if record:
                rec.append((s + 0.5 * h, i_el, info, pm))
                rs.append(r.copy()); Rs.append(R.copy()); ss.append(s + h)
            if not np.all(np.isfinite(r)) or np.abs(r).max() > 1e3 * self.length:
                ok_all = False
                break
        if not record:
            return m, ok_all
        k = len(rec)
        sol = Rod3DSolution(
            ok=ok_all, s=np.array(ss), r=np.array(rs), R=np.array(Rs),
            s_mid=np.array([q[0] for q in rec]), elem=np.array([q[1] for q in rec], int),
            eps0=np.array([q[2][0] for q in rec]), u=np.array([q[2][1] for q in rec]).reshape(k, 3),
            N=np.array([q[2][2] for q in rec]), M=np.array([q[2][3] for q in rec]).reshape(k, 3),
            V=np.array([q[2][4] for q in rec]).reshape(k, 2),
            tendon_force=np.array([q[2][5] for q in rec]).reshape(k, nt),
            phi=np.array([q[3] for q in rec]).reshape(k, nt))
        return m, sol

    def straight_m0(self, lc: LoadCase3D):
        """Base external moment for the undeformed configuration (initial guess)."""
        d3 = self.R0[:, 2]
        m0 = np.asarray(lc.tip_moment, float) + np.cross(self.length * d3, np.asarray(lc.tip_force, float))
        if lc.gravity is not None:
            gv = np.asarray(lc.gravity, float)
            for el in self.elements:
                sm = 0.5 * (el.s0 + el.s1)
                m0 = m0 + np.cross(sm * d3, el.section.mass_per_len * el.length * gv)
        return m0

    @staticmethod
    def scaled(lc: LoadCase3D, lam):
        return LoadCase3D(
            tendons=[Tendon3D(t.force * lam, t.y, t.z, t.mu, t.s_end, t.name) for t in lc.tendons],
            pressure=lc.pressure * lam, tip_force=tuple(lam * np.asarray(lc.tip_force, float)),
            tip_moment=tuple(lam * np.asarray(lc.tip_moment, float)),
            gravity=None if lc.gravity is None else tuple(lam * np.asarray(lc.gravity, float)))

    def solve(self, lc: LoadCase3D, m0_guess=None, ramp=None) -> Rod3DSolution:
        """Static equilibrium. Without a guess, loads with a tip force or gravity are ramped up
        from zero (continuation) so that the physical equilibrium branch is followed."""
        needs_shoot = np.any(np.asarray(lc.tip_force, float) != 0) or lc.gravity is not None
        target = np.asarray(lc.tip_moment, float)
        if not needs_shoot:
            _, sol = self._integrate(lc, target, record=True)
            sol.m0 = target
            return sol
        if m0_guess is None:
            n = ramp or 6
            guess = None
            for lam in np.linspace(1.0 / n, 1.0, n)[:-1]:
                s_l = self._shoot(self.scaled(lc, lam), guess)
                if s_l.ok:
                    guess = s_l.m0
            sol = self._shoot(lc, guess)
        else:
            sol = self._shoot(lc, m0_guess)
        if not sol.ok:                     # snap-through between steps: restart from the straight shape
            alt = self._shoot(lc, None)
            if alt.ok:
                return alt
        return sol

    def _shoot(self, lc: LoadCase3D, m0_guess=None) -> Rod3DSolution:
        target = np.asarray(lc.tip_moment, float)
        from scipy.optimize import root
        x0 = np.asarray(m0_guess if m0_guess is not None else self.straight_m0(lc), float)
        scale = max(np.abs(x0).max(), 1.0)

        def res(v):
            mL, ok = self._integrate(lc, v * scale)
            return (mL - target) / scale if ok else np.full(3, 1e6)

        x, f, ok = _newton_broyden(res, x0 / scale)
        rr = SimpleNamespace(x=x, fun=f, success=ok)
        if not ok:
            rr = root(res, x0 / scale, method="hybr", options={"xtol": 1e-10})
        if not (rr.success and np.max(np.abs(rr.fun)) < 1e-7):
            rr2 = root(res, self.straight_m0(lc) / scale, method="lm", options={"xtol": 1e-12})
            if np.max(np.abs(rr2.fun)) < np.max(np.abs(rr.fun)):
                rr = rr2
        _, sol = self._integrate(lc, rr.x * scale, record=True)
        sol.m0 = rr.x * scale
        if np.max(np.abs(rr.fun)) > 1e-6:
            sol.ok = False
            sol.message = "shooting did not converge (load beyond structural capacity?)"
        return sol


def _newton_broyden(res, x, tol=1e-8, maxit=14):
    """Newton with one finite-difference Jacobian, then Broyden updates and backtracking.
    Usually 5-8 rod integrations instead of ~15 for MINPACK hybr."""
    x = np.asarray(x, float)
    f = res(x)
    if not np.all(np.isfinite(f)) or np.max(np.abs(f)) >= 1e5:
        return x, f, False

    def fd_jac(x, f):
        J = np.empty((len(f), len(x)))
        for i in range(len(x)):
            h = 1e-5 * max(1.0, abs(x[i]))
            xp = x.copy(); xp[i] += h
            J[:, i] = (res(xp) - f) / h
        return J

    J = fd_jac(x, f)
    fresh = True
    for _ in range(maxit):
        if np.max(np.abs(f)) < tol:
            return x, f, True
        try:
            dx = np.linalg.solve(J, -f)
        except np.linalg.LinAlgError:
            return x, f, False
        a, n0 = 1.0, np.linalg.norm(f)
        for _ls in range(8):
            xn = x + a * dx
            fn = res(xn)
            if np.all(np.isfinite(fn)) and np.max(np.abs(fn)) < 1e5 and np.linalg.norm(fn) < n0 * (1 - 1e-4 * a):
                break
            a *= 0.5
        else:
            if fresh:
                return x, f, False
            J, fresh = fd_jac(x, f), True                 # stale Broyden Jacobian: rebuild once
            continue
        s, y = xn - x, fn - f
        J = J + np.outer(y - J @ s, s) / float(s @ s)
        fresh = False
        x, f = xn, fn
    return x, f, bool(np.max(np.abs(f)) < tol)


# ---------------------------------------------------------------------- failure checks in 3-D
class _PlanarView:
    """Lets failure.evaluate() (written for planar bending) check a 3-D solution: each point's
    section is rotated so that its local bending axis becomes the planar one."""

    def __init__(self, elements):
        self.elements = elements


def _rotated_section(sec: Section, psi_deg: int):
    cache = sec.__dict__.setdefault("_rot_cache", {})
    if psi_deg in cache:
        return cache[psi_deg]
    if psi_deg == 0:
        cache[0] = sec
        return sec
    c, s_ = math.cos(math.radians(psi_deg)), math.sin(math.radians(psi_deg))
    Y, Z = np.asarray(sec.Y, float), np.asarray(sec.Z, float)
    Yr, Zr = c * Y + s_ * Z, -s_ * Y + c * Z
    rs = Section.from_maps(f"{sec.name}@{psi_deg}", Yr, Zr, sec.cell, list(sec.frac_maps),
                           cavity_mask=sec.cavity_mask, contact_mask=sec.contact_mask, contact_k=sec.contact_k,
                           bin_h=sec.bin_h, contact_close=getattr(sec, "contact_close", -1.0))
    cache[psi_deg] = rs
    return rs


def planar_equivalent(rod3: Rod3D, sol: Rod3DSolution, step_deg=5):
    """(view_rod, view_sol) with planar fields for failure.evaluate()."""
    from types import SimpleNamespace
    els = []
    kap = np.zeros(len(sol.s_mid))
    psis = np.zeros(len(sol.s_mid), int)
    for i, (u, ie) in enumerate(zip(sol.u, sol.elem)):
        el = rod3.elements[ie]
        u1, u2 = u[0], u[1]
        kb = math.hypot(u1, u2)
        psi = int(round(math.degrees(math.atan2(-u1, u2)) / step_deg)) * step_deg % 360 if kb > 1e-12 else 0
        if psi > 180:
            psi -= 360
        els.append(Element(el.s0, el.s1, _rotated_section(el.section, psi), el.kind, el.meta))
        kap[i] = kb
        psis[i] = psi
    Mperp = np.hypot(sol.M[:, 0], sol.M[:, 1])
    view = SimpleNamespace(s_mid=sol.s_mid, elem=np.arange(len(sol.s_mid)), eps0=sol.eps0, kappa=kap,
                           N=sol.N, M=Mperp, V=np.hypot(sol.V[:, 0], sol.V[:, 1]),
                           tendon_force=sol.tendon_force.max(axis=1) if sol.tendon_force.size else np.zeros(len(kap)),
                           phi=sol.phi.max(axis=1) if sol.phi.size else np.zeros(len(kap)), psi=psis)
    return _PlanarView(els), view


def evaluate_3d(rod3: Rod3D, sol: Rod3DSolution, ctx):
    """Failure assessment of a 3-D solution (bending about the local resultant axis + torsion).
    Torsional shear is added to the interlayer-shear check."""
    from dataclasses import replace
    from types import SimpleNamespace
    from .failure import evaluate, Assessment
    vrod, vsol = planar_equivalent(rod3, sol)
    n = np.asarray(ctx.layer_normal, float)
    if abs(n[1]) < 1e-9 and abs(n[2]) < 1e-9:
        a = evaluate(vrod, vsol, ctx)                         # layers normal to the axis: rotation-free
    else:
        # flat-printed part: the layer normal turns with the local bending direction
        npts = len(vsol.s_mid)
        a = None
        for psi in np.unique(vsol.psi):
            idx = np.where(vsol.psi == psi)[0]
            c, s_ = math.cos(math.radians(psi)), math.sin(math.radians(psi))
            ctx_r = replace(ctx, layer_normal=(n[0], c * n[1] + s_ * n[2], -s_ * n[1] + c * n[2]))
            sub = SimpleNamespace(**{k: (v[idx] if isinstance(v, np.ndarray) and len(v) == npts else v)
                                     for k, v in vars(vsol).items()})
            sub.elem = np.arange(len(idx))
            ag = evaluate(_PlanarView([vrod.elements[i] for i in idx]), sub, ctx_r)
            if a is None:
                a = Assessment(util={m: np.zeros(npts) for m in ag.util},
                               detail={m: [""] * npts for m in ag.util}, s_mid=vsol.s_mid,
                               local_strain_top=np.zeros(npts), local_strain_bot=np.zeros(npts),
                               stress_top=np.zeros(npts), stress_bot=np.zeros(npts),
                               fatigue_cycles=np.zeros(npts), fatigue_detail=[""] * npts)
            a.fatigue_cycles[idx] = ag.fatigue_cycles
            for jj, i in enumerate(idx):
                a.fatigue_detail[i] = ag.fatigue_detail[jj]
            for m in ag.util:
                a.util[m][idx] = ag.util[m]
                for jj, i in enumerate(idx):
                    a.detail[m][i] = ag.detail[m][jj]
            for arr in ("local_strain_top", "local_strain_bot", "stress_top", "stress_bot"):
                v = getattr(ag, arr)
                if v is not None:
                    getattr(a, arr)[idx] = v
    # torsional shear: tau = T r / J on the outer radius, compared with the interlayer shear capacity
    if "interlayer_shear" in a.util and len(sol.s_mid):
        for i, ie in enumerate(sol.elem):
            f2 = fibers2d(rod3.elements[ie].section)
            T = sol.M[i, 2]
            if f2.GJ <= 0 or T == 0:
                continue
            mats = [m for m, *_ in f2.groups if not getattr(m, "is_contact", False)]
            soft = min(mats, key=lambda m: m.initial_modulus())
            G = shear_modulus(soft)
            tau = abs(T) * f2.h * G / f2.GJ
            cap = 0.6 * getattr(soft, "strength_z", soft.uts)
            u = tau / cap if cap > 0 else 0.0
            if u > a.util["interlayer_shear"][i]:
                a.util["interlayer_shear"][i] = u
                a.detail["interlayer_shear"][i] = f"torsion {T:.1f} N mm, tau={tau:.2f} MPa"
    return a
