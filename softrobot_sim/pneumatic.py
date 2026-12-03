"""
Pneumatic chamber analysis on a PartModel (geometry measured from the sliced part).

* hyperelastic membrane model of each flat chamber wall (top, sides, end walls):
  under pressure p a clamped wall of span b and thickness t inflates into a
  circular arc with p*R = t*P_ps(lambda)  (plane-strain Marlow stress), which gives
  wall stretch, bulge height and the ballooning (aneurysm) instability pressure
* chamber-corner tension (side walls carry p*w/2 per unit length) with a
  re-entrant corner Kt  -> layer separation at the wall/base corner
* PneuNet gaps: end walls bulge across the gap; once they touch, the
  remaining pressure is transmitted through the contact and bends the gap region
* strain-limiting layer (PLA/PETG/stiff TPU) shear-lag debond at the chamber ends
"""
from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
from scipy import ndimage

from .failure import kt_inner_corner


def membrane_arc(mat, span, t, p, n=500):
    """Return dict(lam, P, delta, R, unstable, p_max) for a clamped flat wall under pressure p [MPa]."""
    a = np.linspace(1e-4, math.pi / 2, n)
    lam = a / np.sin(a)
    P = mat.plane_strain_stress(lam)
    pres = t * P * 2 * np.sin(a) / span
    i_max = int(np.argmax(pres))
    p_max = float(pres[i_max])
    out = dict(p_max=p_max, unstable=False)
    if p <= 0:
        out.update(lam=1.0, P=0.0, delta=0.0, R=float("inf"))
        return out
    if p >= p_max:
        out.update(lam=float(lam[i_max]), P=float(P[i_max]), delta=span / 2, R=span / 2, unstable=True)
        return out
    j = int(np.argmax(pres >= p))
    j = max(j, 1)
    f = (p - pres[j - 1]) / (pres[j] - pres[j - 1])
    al = a[j - 1] + f * (a[j] - a[j - 1])
    lm = al / math.sin(al)
    R = span / (2 * math.sin(al))
    out.update(lam=lm, P=float(mat.plane_strain_stress(np.array([lm]))[0]), R=R,
               delta=R * (1 - math.cos(al)))
    return out


def contact_pressure(mat, span, t, gap):
    """Pressure at which two facing end walls (bulging gap/2 each) touch."""
    if gap <= 0:
        return 0.0
    al = 2 * math.atan(gap / span)
    if al >= math.pi / 2:
        return float("inf")
    lam = al / math.sin(al)
    P = float(mat.plane_strain_stress(np.array([lam]))[0])
    return t * P * 2 * math.sin(al) / span


def strain_from_stress(mat, sig):
    L = mat.lut
    i0 = np.searchsorted(L["g"], 0.0)
    s = np.maximum.accumulate(L["sig"][i0:])
    return float(np.interp(sig, s, L["g"][i0:]))


@dataclass
class Chamber:
    k0: int
    k1: int
    km: int
    width: float        # lateral span (z)
    height: float       # span in bending direction (y)
    y_c: float
    area: float
    t_top: float
    t_base: float
    t_side: float
    t_end0: float
    t_end1: float
    face0: str          # what is beyond the first end wall: shared | gap | end
    face1: str
    gap0: float
    gap1: float


class PneumaticAnalysis:
    def __init__(self, pm):
        self.pm = pm
        self.mat = pm.soft
        self.corner_r = float(pm.cfg["pneumatic"].get("corner_radius", 0.2))
        self.chambers = self._measure()
        self._pneunet_contact()

    # -------------------------------------------------------------- geometry
    def _uv_index(self, y, z):
        """Pixel index of section point (y, z); None if outside the sliced grid."""
        pm = self.pm
        b = pm.b
        u = pm.c_uv[0] + y * b[0] - z * b[1]
        v = pm.c_uv[1] + y * b[1] + z * b[0]
        iu = int(np.abs(pm.U - u).argmin())
        if abs(pm.U[iu] - u) > 0.51 * pm.du[iu]:
            return None
        iv = int(round((v - pm.V[0]) / pm.dv))
        if not (0 <= iv < len(pm.V)):
            return None
        return iu, iv

    def _ray(self, k, y, z, dy, dz, step=0.05, maxlen=30.0):
        """Thickness of design material starting at (y,z) going along (dy,dz)."""
        D = self.pm.D[k]
        tdist = 0.0
        started = False
        t_in = 0.0
        while tdist < maxlen:
            ij = self._uv_index(y + dy * tdist, z + dz * tdist)
            solid = ij is not None and D[ij]
            if solid and not started:
                started = True
                t_in = tdist
            elif not solid and started:
                return tdist - t_in
            elif not started and tdist > 1.0:
                return 0.0
            tdist += step
        return tdist - t_in

    def _measure(self):
        pm = self.pm
        cav = np.zeros_like(pm.D)
        for v in pm.cavities:
            cav |= v.mask
        area = (cav * pm.cell[None]).sum(axis=(1, 2))
        big = area > 0.3 * area.max()
        lab, n = ndimage.label(big)
        chambers = []
        Y, Z = pm.Ysec, pm.Zsec
        px = max(float(np.median(pm.du)), pm.dv)
        for i in range(1, n + 1):
            ks = np.nonzero(lab == i)[0]
            k0, k1 = int(ks[0]), int(ks[-1])
            km = int(ks[len(ks) // 2])
            m = cav[km]
            yv, zv = Y[m], Z[m]
            y_top, y_bot = yv.max() + px / 2, yv.min() - px / 2
            z_max, z_min = zv.max() + px / 2, zv.min() - px / 2
            y_c, z_c = 0.5 * (y_top + y_bot), 0.5 * (z_max + z_min)
            t_top = self._ray(km, y_top, z_c, 1, 0)
            t_base = self._ray(km, y_bot, z_c, -1, 0)
            t_side = min(self._ray(km, y_c, z_max, 0, 1), self._ray(km, y_c, z_min, 0, -1))
            fp = m
            def walk(start, step):
                t = 0.0; k = start
                while 0 <= k < len(pm.thick) and pm.D[k][fp].mean() > 0.5 and cav[k][fp].mean() <= 0.3:
                    t += pm.thick[k]; k += step
                if not (0 <= k < len(pm.thick)):
                    return t, "end", 0.0
                if cav[k][fp].mean() > 0.3:
                    return t, "shared", 0.0
                g = 0.0
                while 0 <= k < len(pm.thick) and pm.D[k][fp].mean() <= 0.5 and not cav[k][fp].mean() > 0.3:
                    g += pm.thick[k]; k += step
                if not (0 <= k < len(pm.thick)):
                    return t, "end", g
                return t, "gap", g
            t0, f0, g0 = walk(k0 - 1, -1)
            t1, f1, g1 = walk(k1 + 1, +1)
            chambers.append(Chamber(k0, k1, km, z_max - z_min, y_top - y_bot, float(y_c),
                                    float(area[km]), t_top, t_base, t_side, t0, t1, f0, f1, g0, g1))
        if not chambers:
            raise ValueError("no chambers measured")
        return chambers

    def _pneunet_contact(self):
        """Gaps between chamber blocks transmit pressure once the bulging end walls touch."""
        pm = self.pm
        ch = self.chambers
        self.p_contact = []
        for a, b in zip(ch[:-1], ch[1:]):
            if a.face1 == "gap" and b.face0 == "gap":
                span = min(a.width, a.height)
                t_end = min(a.t_end1, b.t_end0)
                gap = a.gap1
                pc = contact_pressure(self.mat, span, max(t_end, 0.1), gap)
                self.p_contact.append(pc)
                if not math.isfinite(pc):
                    continue
                A = 0.5 * (a.area + b.area)
                ya = 0.5 * (a.y_c + b.y_c)
                for k in range(a.k1 + 1, b.k0):
                    el = pm.elements[k]
                    el.meta = dict(el.meta)
                    el.meta.setdefault("p_extra", []).append((A, ya, pc))

    # -------------------------------------------------------------- checks
    def _wall_check(self, span, t, p, n_dir2, label, corner=True):
        mat = self.mat
        r = membrane_arc(mat, span, max(t, 0.05), p)
        out = {}
        out["ballooning"] = (p / r["p_max"] if r["p_max"] > 0 else 99.0,
                             f"{label}: span {span:.1f} mm, t {t:.2f} mm, instability at "
                             f"{r['p_max']*1000:.0f} kPa")
        e_n = r["lam"] - 1.0
        s_n = r["P"]
        Kt = kt_inner_corner(t, self.corner_r) if corner else 1.0
        s_l, e_l = mat.neuber_local(s_n, e_n, Kt)
        s_lz, e_lz = mat.neuber_local(s_n, e_n, Kt * mat.layer_Kt)
        u_in = float(e_l) / mat.elong_break * (1 - n_dir2)
        u_z = max(float(s_lz) / mat.strength_z, float(e_lz) / mat.break_strain_z) * n_dir2
        out["wall_rupture"] = (u_in, f"{label} edge, stretch {100*e_n:.0f}% (local {100*float(e_l):.0f}%), "
                                     f"bulge {r['delta']:.2f} mm")
        out["wall_layer_separation"] = (u_z, f"{label} edge (Kt={Kt:.2f}), wall stress {s_n:.2f} MPa")
        return out

    def checks(self, p, sol):
        """Return {mode: (util, detail)} at pressure p [MPa]."""
        pm = self.pm
        mat = self.mat
        n = np.asarray(pm.ctx.layer_normal, float)
        ny2, nz2 = n[1] ** 2, n[2] ** 2
        res = {}

        def put(d):
            for k, v in d.items():
                if k not in res or v[0] > res[k][0]:
                    res[k] = v
        for i, c in enumerate(self.chambers):
            tag = f"chamber {i+1}"
            put(self._wall_check(c.width, c.t_top, p, nz2, f"{tag} outer wall"))
            put(self._wall_check(c.height, c.t_side, p, ny2, f"{tag} side wall"))
            for t_e, face in ((c.t_end0, c.face0), (c.t_end1, c.face1)):
                if face in ("gap", "end") and t_e > 0:
                    put(self._wall_check(min(c.width, c.height), t_e, p, max(ny2, nz2), f"{tag} end wall"))
            # corner: side walls carry the lid force p*w/2 per unit length
            sig_v = p * c.width / (2 * max(c.t_side, 0.05))
            e_v = strain_from_stress(mat, sig_v)
            Kt = kt_inner_corner(c.t_side, self.corner_r)
            s_lz, e_lz = mat.neuber_local(sig_v, e_v, Kt * mat.layer_Kt)
            u = max(float(s_lz) / mat.strength_z, float(e_lz) / mat.break_strain_z) * ny2
            s_l, e_l = mat.neuber_local(sig_v, e_v, Kt)
            u_in = float(e_l) / mat.elong_break * (1 - ny2)
            put({"corner_layer_separation": (u, f"{tag} wall-to-base corner, side wall tension "
                                                f"{sig_v:.2f} MPa x Kt {Kt:.2f}"),
                 "wall_rupture": (u_in, f"{tag} wall-to-base corner")})
        # strain-limiting layer debond (shear lag at the ends)
        stiff = [m for m in pm.tool_mat.values() if m is not mat]
        if stiff and len(sol.s_mid):
            c = self.chambers[-1]
            k = c.km
            el = pm.elements[k]
            steps = np.nonzero(sol.elem == k)[0]
            if len(steps):
                j = steps[0]
                e0, kap = sol.eps0[j], sol.kappa[j]
                N_s = 0.0; A_s = 0.0; E_s = None
                for f in el.section.solid_fibers:
                    if f.material is not mat:
                        N_s += float((f.material.stress(e0 - kap * f.y) * f.A).sum())
                        A_s += f.A.sum(); E_s = f.material.initial_modulus()
                if A_s > 0:
                    b = self._bond_width(k, mat)
                    if b > 0:
                        t_s = A_s / b
                        G = mat.initial_modulus() / 3
                        ls = math.sqrt(E_s * t_s * max(c.t_base, 0.4) / G)
                        tau = abs(N_s) / (b * ls)
                        from .materials import get_interface
                        other = [m for m in stiff][0]
                        inf = get_interface(mat, other)
                        put({"debond": (tau / (0.6 * inf["bond_strength"]),
                                        f"{inf['key']} bond at the tip end of the strain-limiting layer, "
                                        f"layer force {abs(N_s):.1f} N, shear-lag {ls:.1f} mm, tau {tau:.2f} MPa")})
        return res

    def _bond_width(self, k, soft):
        pm = self.pm
        sec = pm.elements[k].section
        dom = sec.mat_id
        mats = sec.materials
        soft_i = [i for i, m in enumerate(mats) if m is soft]
        if not soft_i:
            return 0.0
        si = soft_i[0]
        A = dom == si
        B = (dom >= 0) & (dom != si)
        edges = (A[1:, :] & B[:-1, :]).sum() + (A[:-1, :] & B[1:, :]).sum()
        e_u = edges * pm.dv
        edges_v = (A[:, 1:] & B[:, :-1]).sum() + (A[:, :-1] & B[:, 1:]).sum()
        e_v = edges_v * float(np.median(pm.du))
        return float(e_u + e_v)

    def describe(self):
        lines = []
        for i, c in enumerate(self.chambers):
            lines.append(f"  chamber {i+1}: slices {c.k0}-{c.k1}, cavity {c.width:.1f} (lateral) x "
                         f"{c.height:.1f} mm, outer wall {c.t_top:.2f}, side {c.t_side:.2f}, base {c.t_base:.2f}, "
                         f"end walls {c.t_end0:.2f}/{c.t_end1:.2f} mm ({c.face0}/{c.face1})")
        if self.p_contact:
            pcs = [f"{p*1000:.0f}" if math.isfinite(p) else "never" for p in self.p_contact]
            lines.append("  PneuNet wall contact pressure per gap [kPa]: " + ", ".join(pcs))
        return "\n".join(lines)
