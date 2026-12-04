"""
Multi-material cross-sections for planar bending.

A cross-section lies in the (y, z) plane; bending happens in the x-y plane
(y = bending direction, z = lateral). A section is a set of pixels, each with
a *fill fraction* per material (1.0 for parametric solids, 0..1 when the
pixels come from real sliced toolpaths: bead gaps, sparse infill, etc.).
Pixels are collapsed into strips in y, because for planar bending only y
matters:

    strain(y)   = eps0 - kappa * y
    N           =  sum sigma(strain) dA
    M           = -sum sigma(strain) * y dA     (M > 0  <->  kappa > 0, bends toward +y)

Pseudo "contact fibers" in gap regions (notch gaps, disk gaps) carry no stress
until the gap closes (virtual strain reaches the slice's closure strain, -1 for a gap of
uniform stiffness): this produces the stiffening / geometric angle limit when notches or
disks touch. For gaps whose stiffness varies along the gap (hourglass necks between disks)
each slice gets a closure strain proportional to its bending compliance, so the whole gap
closes together when the integrated shortening of the gap equals its length.

Two ways to build a section:
  * parametric:  Section(name, y_range, z_range).add(shape, mat).cut(...).finalize()
  * from a sliced / voxelised part: Section.from_maps(...)
"""
from __future__ import annotations

import numpy as np

from .materials import Material


# ------------------------------------------------------------------ shape helpers
def rect(y0, y1, z0, z1):
    return lambda Y, Z: (Y >= y0) & (Y <= y1) & (Z >= z0) & (Z <= z1)


def circle(yc, zc, r):
    return lambda Y, Z: (Y - yc) ** 2 + (Z - zc) ** 2 <= r * r


def rounded_rect(y0, y1, z0, z1, r):
    r = max(0.0, min(r, 0.5 * (y1 - y0), 0.5 * (z1 - z0)))
    def f(Y, Z):
        inside = rect(y0, y1, z0, z1)(Y, Z)
        if r <= 0:
            return inside
        cy = np.clip(Y, y0 + r, y1 - r)
        cz = np.clip(Z, z0 + r, z1 - r)
        return inside & ((Y - cy) ** 2 + (Z - cz) ** 2 <= r * r)
    return f


def above(y0):
    return lambda Y, Z: Y > y0


def below(y0):
    return lambda Y, Z: Y < y0


class ContactGap:
    """Pseudo material for gaps: zero stress until closure (strain <= e_close), then stiff."""
    is_contact = True
    is_hyperelastic = False
    family = "contact"
    model = "contact"
    density = 0.0

    def __init__(self, stiffness, e_close=-1.0):
        self.k = float(stiffness)
        self.e_close = float(e_close)
        self.name = "contact" if self.e_close == -1.0 else f"contact{self.e_close:.4f}"

    def stress_tangent(self, eps):
        eps = np.asarray(eps, float)
        pen = eps - self.e_close
        closed = pen < 0
        return np.where(closed, self.k * pen, 0.0), np.where(closed, self.k, 0.0)

    def stress(self, eps):
        return self.stress_tangent(eps)[0]

    def initial_modulus(self):
        return 0.0


class FiberSet:
    def __init__(self, material, y, A, frac_map):
        self.material = material
        self.y = y
        self.A = A
        self.frac_map = frac_map  # pixel fill fraction of this material (for plots)

    @property
    def is_contact(self):
        return getattr(self.material, "is_contact", False)


class Section:
    """Pixel cross-section. Parametric build: add()/cut()/cavity()/contact() then finalize()."""

    def __init__(self, name, y_range=(-1, 1), z_range=(-1, 1), ny=241, nz=161):
        self.name = name
        # cell-centred grid: cells exactly tile the bounding box
        self.dy = (y_range[1] - y_range[0]) / ny
        self.dz = (z_range[1] - z_range[0]) / nz
        self.ys = y_range[0] + (np.arange(ny) + 0.5) * self.dy
        self.zs = z_range[0] + (np.arange(nz) + 0.5) * self.dz
        self.Y, self.Z = np.meshgrid(self.ys, self.zs, indexing="ij")
        self.cell = self.dy * self.dz
        self.bin_h = self.dy
        self.mat_id = -np.ones(self.Y.shape, dtype=int)      # -1 empty
        self.materials: list = []
        self.cavity_mask = np.zeros(self.Y.shape, dtype=bool)
        self.contact_mask = np.zeros(self.Y.shape, dtype=bool)
        self.contact_k = None
        self.fibers: list[FiberSet] = []
        self.frac_maps = None
        self.cavity_area = 0.0
        self.cavity_y = 0.0
        self.meta = {}

    # ---------------------------------------------------------------- parametric building
    def _mid(self, material):
        for i, m in enumerate(self.materials):
            if m is material:
                return i
        self.materials.append(material)
        return len(self.materials) - 1

    def add(self, shape, material: Material):
        self.mat_id[shape(self.Y, self.Z)] = self._mid(material)
        return self

    def cut(self, shape):
        self.mat_id[shape(self.Y, self.Z)] = -1
        return self

    def cavity(self, shape):
        m = shape(self.Y, self.Z)
        self.mat_id[m] = -1
        self.cavity_mask |= m
        return self

    def contact(self, shape, stiffness):
        """Region of empty space that closes like a gap (notch / disk spacing)."""
        m = shape(self.Y, self.Z) & (self.mat_id < 0) & ~self.cavity_mask
        self.contact_mask |= m
        self.contact_k = stiffness
        return self

    def finalize(self):
        if self.frac_maps is None:
            self.frac_maps = [(m, (self.mat_id == i).astype(float)) for i, m in enumerate(self.materials)]
        self._bin()
        return self

    # ---------------------------------------------------------------- from sliced part
    @classmethod
    def from_maps(cls, name, Y, Z, cell, frac_maps, cavity_mask=None, contact_mask=None,
                  contact_k=None, bin_h=None, contact_close=-1.0):
        """Build from pixel maps already expressed in section coordinates.

        Y, Z      : 2-D arrays of pixel-centre coordinates (bending / lateral), any orientation
        cell      : pixel area [mm^2]
        frac_maps : list of (material, fill fraction 2-D array)
        """
        s = cls.__new__(cls)
        s.name = name
        s.Y, s.Z = Y, Z
        s.cell = cell
        s.bin_h = bin_h or float(np.sqrt(np.median(cell)))
        s.dy = s.dz = float(np.sqrt(np.median(cell)))
        s.ys = np.unique(np.round(Y, 6)) if Y.ndim == 1 else None
        s.frac_maps = [(m, f) for m, f in frac_maps if f.sum() > 0]
        s.materials = [m for m, _ in s.frac_maps]
        tot = sum(f for _, f in s.frac_maps) if s.frac_maps else np.zeros(Y.shape)
        dom = np.full(Y.shape, -1, dtype=int)
        if s.frac_maps:
            stack = np.stack([f for _, f in s.frac_maps])
            dom = np.where(tot > 0.25, np.argmax(stack, axis=0), -1)
        s.mat_id = dom
        s.cavity_mask = cavity_mask if cavity_mask is not None else np.zeros(Y.shape, bool)
        s.contact_mask = contact_mask if contact_mask is not None else np.zeros(Y.shape, bool)
        s.contact_k = contact_k
        s.contact_close = float(contact_close)
        s.fibers = []
        s.meta = {}
        s._bin()
        return s

    # ---------------------------------------------------------------- binning
    def _bin(self):
        Yf = self.Y.ravel()
        h = self.bin_h
        y0 = Yf.min() - 0.5 * h
        idx = np.floor((Yf - y0) / h).astype(int)
        nb = idx.max() + 1
        centers = y0 + (np.arange(nb) + 0.5) * h
        self._bins = (y0, h, nb, centers, idx)

        cellf = np.broadcast_to(np.asarray(self.cell, float), self.Y.shape).ravel()

        def strips(weight):
            w = weight.ravel() * cellf
            A = np.bincount(idx, weights=w, minlength=nb)
            Ay = np.bincount(idx, weights=w * Yf, minlength=nb)
            keep = A > 1e-12
            return np.where(keep, Ay / np.maximum(A, 1e-30), centers)[keep], A[keep], A

        self.fibers = []
        for mat, f in self.frac_maps:
            y, A, _ = strips(f)
            if len(A):
                self.fibers.append(FiberSet(mat, y, A, f))
        if self.contact_mask is not None and self.contact_mask.any():
            y, A, _ = strips(self.contact_mask.astype(float))
            self.fibers.append(FiberSet(ContactGap(self.contact_k, getattr(self, "contact_close", -1.0)), y, A, self.contact_mask.astype(float)))
        self.cavity_area = float((self.cavity_mask.ravel() * cellf).sum())
        self.cavity_y = float(self.Y[self.cavity_mask].mean()) if self.cavity_area > 0 else 0.0
        # linear-elastic properties (initial moduli)
        EA = ES = EI = A = 0.0
        for fs in self.solid_fibers:
            E = fs.material.initial_modulus()
            EA += E * fs.A.sum(); ES += E * (fs.A * fs.y).sum(); EI += E * (fs.A * fs.y ** 2).sum()
            A += fs.A.sum()
        self.area = A
        self.EA0 = EA
        self.y_c = ES / EA if EA > 0 else 0.0
        self.EI0 = EI - EA * self.y_c ** 2
        self.mass_per_len = sum(fs.A.sum() * fs.material.density for fs in self.solid_fibers) * 1e-9  # kg/mm
        # width profile & first moment for elastic shear estimate
        Eref = max(EA / max(A, 1e-12), 1e-12)
        EAb = np.zeros(nb)
        Ab = np.zeros(nb)
        for mat, f in self.frac_maps:
            _, _, Afull = strips(f)
            EAb += mat.initial_modulus() * Afull
            Ab += Afull
        self.b_y = Ab / h
        q = (EAb / Eref) * (centers - self.y_c)
        self.Q_y = np.cumsum(q[::-1])[::-1]
        self.y_bins = centers
        self.EI_ref = self.EI0 / Eref

    # ---------------------------------------------------------------- properties
    @property
    def solid_fibers(self):
        return [f for f in self.fibers if not f.is_contact]

    def materials_present(self):
        return [f.material for f in self.solid_fibers]

    def y_extent(self, material=None):
        ys = [f.y for f in self.solid_fibers if material is None or f.material is material]
        ys = np.concatenate(ys)
        return ys.min() - 0.5 * self.bin_h, ys.max() + 0.5 * self.bin_h

    def signature(self):
        """Hashable fingerprint (for reusing identical sections)."""
        parts = []
        for f in self.fibers:
            parts.append((f.material.name, np.round(f.y, 3).tobytes(), np.round(f.A, 4).tobytes()))
        return hash((tuple(parts), round(self.cavity_area, 3), round(self.cavity_y, 3)))

    # ---------------------------------------------------------------- mechanics
    def _packed(self):
        """Fibres grouped by material, with P = [1, -y] per fibre: (N, M) = P @ (sigma A) and
        K = (P tA) @ P^T give the same sums as fibre-by-fibre loops in two small matrix products."""
        key = tuple((id(f.material), id(f.y), id(f.A)) for f in self.fibers)
        pk = getattr(self, "_pack", None)
        if pk is None or pk[0] != key:
            groups = {}
            for f in self.fibers:
                groups.setdefault(id(f.material), [f.material, [], []])
                groups[id(f.material)][1].append(np.asarray(f.y, float))
                groups[id(f.material)][2].append(np.asarray(f.A, float))
            out = []
            for mat, ys, As in groups.values():
                y, A = np.concatenate(ys), np.concatenate(As)
                out.append((mat, y, A, np.vstack([np.ones_like(y), -y])))
            pk = self._pack = (key, out)
        return pk[1]

    def resultants(self, eps0, kappa):
        F = np.zeros(2)
        K = np.zeros((2, 2))
        for mat, y, A, P in self._packed():
            s, t = mat.stress_tangent(eps0 - kappa * y)
            F += P @ (s * A)
            K += (P * (t * A)) @ P.T
        return F[0], F[1], K

    def solve(self, N_t, M_t, x0=None, tol=1e-10, maxit=60):
        """Find (eps0, kappa) with N(eps0,kappa)=N_t and M=M_t. Returns (eps0, kappa, ok)."""
        if x0 is None:
            kap = M_t / self.EI0 if self.EI0 > 0 else 0.0
            e_c = N_t / self.EA0 if self.EA0 > 0 else 0.0
            x0 = (e_c + kap * self.y_c, kap)
        e0, k = float(x0[0]), float(x0[1])
        yall = np.concatenate([f.y for f in self.fibers])
        h = max(np.abs(yall).max(), 1e-6)
        Nsc = max(abs(N_t), 1e-6 * self.EA0, 1e-9)
        Msc = max(abs(M_t), 1e-6 * self.EI0 / h, 1e-9)
        N, M, K = self.resultants(e0, k)
        res = np.array([N - N_t, M - M_t])
        for _ in range(maxit):
            if abs(res[0]) / Nsc < 1e-8 and abs(res[1]) / Msc < 1e-8:
                return e0, k, True
            try:
                dx = np.linalg.solve(K, -res)
            except np.linalg.LinAlgError:
                return e0, k, False
            de_max = abs(dx[0]) + abs(dx[1]) * h
            lim = 0.08
            if de_max > lim:
                dx *= lim / de_max
            r0 = np.hypot(res[0] / Nsc, res[1] / Msc)
            a = 1.0
            for _ls in range(12):
                e1, k1 = e0 + a * dx[0], k + a * dx[1]
                N1, M1, K1 = self.resultants(e1, k1)
                res1 = np.array([N1 - N_t, M1 - M_t])
                if np.hypot(res1[0] / Nsc, res1[1] / Msc) < r0 * (1 - 1e-4 * a) or a < 1e-3:
                    break
                a *= 0.5
            e0, k, res, K = e1, k1, res1, K1
            if abs(a * dx[0]) < tol and abs(a * dx[1]) * h < tol:
                ok = abs(res[0]) / Nsc < 1e-5 and abs(res[1]) / Msc < 1e-5
                if not ok:
                    return self._solve_fallback(N_t, M_t, (e0, k), x0, Nsc, Msc)
                return e0, k, ok
        ok = abs(res[0]) / Nsc < 1e-5 and abs(res[1]) / Msc < 1e-5
        if not ok:
            return self._solve_fallback(N_t, M_t, (e0, k), x0, Nsc, Msc)
        return e0, k, ok

    def _solve_fallback(self, N_t, M_t, x_last, x0, Nsc, Msc):
        """Powell hybrid method from several starts (handles kinks: yield, gap closure)."""
        from scipy.optimize import root
        f = lambda x: np.array([(self.resultants(x[0], x[1])[0] - N_t) / Nsc,
                                (self.resultants(x[0], x[1])[1] - M_t) / Msc])
        starts = [x_last, x0]
        if self.EI0 > 0:
            starts.append((N_t / self.EA0 + M_t / self.EI0 * self.y_c, M_t / self.EI0))
        for st in starts:
            r = root(f, np.asarray(st, float), method="hybr")
            if r.success and np.all(np.abs(r.fun) < 1e-5):
                return float(r.x[0]), float(r.x[1]), True
        return float(x_last[0]), float(x_last[1]), False

    def shear_stress_max(self, V):
        """Elastic estimate of the max transverse shear stress (Jourawski) and its y."""
        with np.errstate(divide="ignore", invalid="ignore"):
            tau = np.where(self.b_y > 1e-9, np.abs(V) * np.abs(self.Q_y) / (self.EI_ref * self.b_y), 0.0)
        i = int(np.argmax(tau))
        return float(tau[i]), float(self.y_bins[i])

    def stress_map(self, eps0, kappa):
        """Pixel map of axial stress of the dominant material (NaN where empty)."""
        S = np.full(self.Y.shape, np.nan)
        for i, m in enumerate(self.materials):
            reg = self.mat_id == i
            S[reg] = m.stress(eps0 - kappa * self.Y[reg])
        return S
