"""
Voxel representation of a printed part (build coordinates: X, Y on the bed, Z = build direction).

Each voxel stores the deposited *fill fraction* per extruder (0..255 -> 0..1).
One voxel layer = one printed layer (sliced input) or dz (mesh input).

`design` = where the designer intended solid material (outer shape incl. infill region)
`holes`  = enclosed design voids in a layer (tendon lumens, air chambers, bores)
Anything else is exterior (including notch / disk gaps that open to the outside).
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

from .. import progress as prog
from .gcode_io import GcodeModel, print_settings_summary
from .mesh_io import slice_mesh_fill

PART_CATS = ("wall", "infill", "solid")


@dataclass
class VoxelModel:
    x0: float
    y0: float
    dx: float
    z_bot: np.ndarray
    z_top: np.ndarray
    frac: dict                      # tool -> uint8 (nl, nx, ny)
    design: np.ndarray              # bool (nl, nx, ny)
    holes: np.ndarray               # bool (nl, nx, ny)
    tool_material: dict = field(default_factory=dict)  # tool -> material name hint (from file)
    settings: dict = field(default_factory=dict)
    print_summary: dict = field(default_factory=dict)
    source: str = ""
    kind: str = "mesh"              # gcode | mesh | parametric
    build_z_known: bool = True
    warnings: list = field(default_factory=list)
    infill: np.ndarray = None       # bool (nl, nx, ny): sparse-infill deposits (None = unknown / none)

    @property
    def shape(self):
        return self.design.shape

    @property
    def layer_h(self):
        return self.z_top - self.z_bot

    def fill(self, tool):
        return self.frac[tool].astype(np.float32) / 255.0

    def total_fill(self):
        tot = np.zeros(self.design.shape, np.float32)
        for t in self.frac:
            tot += self.fill(t)
        return np.minimum(tot, 1.0)

    def extents(self):
        # bounding box from the projections on each axis (same as argwhere(design).min/max, without
        # listing every filled voxel)
        lo, hi = [], []
        for ax in range(3):
            nz = np.flatnonzero(self.design.any(axis=tuple(a for a in range(3) if a != ax)))
            lo.append(nz[0]); hi.append(nz[-1])
        return dict(z=(self.z_bot[lo[0]], self.z_top[hi[0]]),
                    x=(self.x0 + lo[1] * self.dx, self.x0 + (hi[1] + 1) * self.dx),
                    y=(self.y0 + lo[2] * self.dx, self.y0 + (hi[2] + 1) * self.dx))

    def keep_largest_component(self):
        lab, n = ndimage.label(self.design, structure=np.ones((3, 3, 3)))
        if n <= 1:
            return
        sizes = np.bincount(lab.ravel())[1:]
        keep = np.argmax(sizes) + 1
        frac_removed = 1 - sizes[keep - 1] / sizes.sum()
        self.warnings.append(f"{n} separate bodies found; kept the largest "
                             f"({100*(1-frac_removed):.1f}% of material). Use [part] object = \"name\" "
                             f"to pick a specific object.")
        m = lab == keep
        self.design &= m
        for t in self.frac:
            self.frac[t] = np.where(m, self.frac[t], 0).astype(np.uint8)
        if self.infill is not None:
            self.infill &= m
        self._crop()

    def _crop(self, margin=2):
        idx = np.argwhere(self.design)
        lo = np.maximum(idx.min(0) - [0, margin, margin], 0)
        hi = np.minimum(idx.max(0) + [1, margin + 1, margin + 1], self.design.shape)
        sl = tuple(slice(a, b) for a, b in zip(lo, hi))
        self.design = self.design[sl]
        self.holes = self.holes[sl]
        for t in self.frac:
            self.frac[t] = self.frac[t][sl]
        if self.infill is not None:
            self.infill = self.infill[sl]
        self.x0 += lo[1] * self.dx
        self.y0 += lo[2] * self.dx
        self.z_bot = self.z_bot[lo[0]:hi[0]]
        self.z_top = self.z_top[lo[0]:hi[0]]

    def summary(self):
        e = self.extents()
        nl, nx, ny = self.design.shape
        tools = ", ".join(f"T{t}={self.tool_material.get(t, '?')}" for t in sorted(self.frac))
        dens = self.total_fill()[self.design].mean() if self.design.any() else 0
        return (f"{self.kind} model from {self.source}: {e['x'][1]-e['x'][0]:.1f} x {e['y'][1]-e['y'][0]:.1f} x "
                f"{e['z'][1]-e['z'][0]:.1f} mm, {nl} layers, pixel {self.dx:g} mm, extruders [{tools}], "
                f"mean fill inside design = {100*dens:.0f}%")


# ============================================================================ helpers
def _classify_layer(walls, dep, min_hole_px, nonwall=None, any_dep=None):
    """Design mask + enclosed holes for one layer (2-D bool arrays).

    walls   : pixels touched by perimeter beads (closed barrier)
    dep     : pixels with infill / solid-fill deposits (non-wall features)
    any_dep : pixels with any deposit (for the final design mask)
    """
    any_dep = dep if any_dep is None else any_dep
    empty = ~walls
    lab, n = ndimage.label(empty)
    border = np.unique(np.r_[lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]])
    has_dep = np.zeros(n + 1, bool)
    has_dep[np.unique(lab[dep & empty])] = True
    size = np.bincount(lab.ravel(), minlength=n + 1)
    interior = np.ones(n + 1, bool)
    interior[border] = False
    interior[0] = False
    solid_lab = interior & has_dep
    hole_lab = interior & ~has_dep & (size >= min_hole_px)
    tiny = interior & ~has_dep & (size < min_hole_px)       # slivers between perimeters
    holes = hole_lab[lab]
    design = (walls | any_dep | solid_lab[lab] | tiny[lab]) & ~holes
    return design, holes


def _enclosed_holes(design2d, min_hole_px=1):
    lab, n = ndimage.label(~design2d)
    border = np.unique(np.r_[lab[0, :], lab[-1, :], lab[:, 0], lab[:, -1]])
    size = np.bincount(lab.ravel(), minlength=n + 1)
    ok = np.ones(n + 1, bool)
    ok[border] = False
    ok[0] = False
    ok &= size >= min_hole_px
    return ok[lab]


# ============================================================================ from G-code
def from_gcode(gm: GcodeModel, dx=0.1, oversample=4, objects=None, include_support=False) -> VoxelModel:
    from PIL import Image, ImageDraw
    cats = PART_CATS + (("support",) if include_support else ())
    # object filter
    obj_ok = None
    if objects:
        wanted = [o.lower() for o in ([objects] if isinstance(objects, str) else objects)]
        obj_ok = {i for i, nm in enumerate(gm.objects) if any(w in nm.lower() for w in wanted)}
        if not obj_ok:
            raise ValueError(f"object filter {objects} matched none of {gm.objects}")
    xs0, xs1, ys0, ys1 = gm.bbox(cats)
    pad = 3 * dx
    x0, y0 = xs0 - pad, ys0 - pad
    nx = int(np.ceil((xs1 - xs0 + 2 * pad) / dx))
    ny = int(np.ceil((ys1 - ys0 + 2 * pad) / dx))
    px = dx / oversample
    W, H = nx * oversample, ny * oversample
    tools = gm.tools_used
    layers = [L for L in gm.layers if np.isin(L.cat, cats).any()]
    nl = len(layers)
    frac = {t: np.zeros((nl, nx, ny), np.uint8) for t in tools}
    walls_all = np.zeros((nl, nx, ny), bool)
    nonwall_all = np.zeros((nl, nx, ny), bool)
    infill_all = np.zeros((nl, nx, ny), bool)
    z_bot = np.zeros(nl); z_top = np.zeros(nl)

    def down(img):
        a = np.asarray(img, dtype=np.float32).T / 255.0          # (W, H) -> x, y
        return a.reshape(nx, oversample, ny, oversample).mean(axis=(1, 3))

    for li, L in enumerate(layers):
        prog.step(li, len(layers), f"Voxelising layer {li + 1} of {len(layers)}")
        z_top[li] = L.z
        z_bot[li] = L.z - L.h
        m = np.isin(L.cat, cats)
        if obj_ok is not None:
            m &= np.isin(L.obj, list(obj_ok))
        imgs = {t: Image.new("L", (W, H), 0) for t in tools}
        draws = {t: ImageDraw.Draw(imgs[t]) for t in tools}
        wimg = Image.new("L", (W, H), 0)
        wdraw = ImageDraw.Draw(wimg)
        nimg = Image.new("L", (W, H), 0)
        ndraw = ImageDraw.Draw(nimg)
        iimg = Image.new("L", (W, H), 0)
        idraw = ImageDraw.Draw(iimg)
        S = (L.seg[m] - [x0, y0, x0, y0]) / px
        Wd = L.width[m] / px
        T = L.tool[m]
        C = L.cat[m]
        for (a, b, c, d), w, t, cat in zip(S.tolist(), Wd.tolist(), T.tolist(), C.tolist()):
            wi = max(1, int(round(w)))
            r = 0.5 * w
            dr = draws[t]
            dr.line((a, b, c, d), fill=255, width=wi)
            dr.ellipse((c - r, d - r, c + r, d + r), fill=255)
            dr.ellipse((a - r, b - r, a + r, b + r), fill=255)
            if cat == "wall":
                wdraw.line((a, b, c, d), fill=255, width=wi)
                wdraw.ellipse((c - r, d - r, c + r, d + r), fill=255)
            else:
                ndraw.line((a, b, c, d), fill=255, width=wi)
                if cat == "infill":
                    idraw.line((a, b, c, d), fill=255, width=wi)
        tot = np.zeros((nx, ny), np.float32)
        for t in tools:
            f = down(imgs[t])
            # later tools do not overwrite: overlap shared proportionally
            frac[t][li] = np.clip(f * 255, 0, 255).astype(np.uint8)
            tot += f
        walls_all[li] = down(wimg) > 0.02
        nonwall_all[li] = down(nimg) > 0.5
        infill_all[li] = down(iimg) > 0.5
    # normalise overlaps (two tools in same voxel)
    tot = sum(frac[t].astype(np.float32) for t in tools)
    over = tot > 255
    if over.any():
        for t in tools:
            frac[t] = np.where(over, frac[t] * 255.0 / np.maximum(tot, 1), frac[t]).astype(np.uint8)
    design = np.zeros((nl, nx, ny), bool)
    holes = np.zeros((nl, nx, ny), bool)
    min_hole_px = max(2, int(0.15 / dx ** 2))
    totf = sum(frac[t].astype(np.float32) for t in tools) / 255.0
    # sparse infill is often printed only every n-th layer: neighbouring layers' sparse infill
    # marks the region as (porous) solid. Bridges/skins are not used, so chamber ceilings stay voids.
    infill_ctx = ndimage.maximum_filter1d(infill_all.astype(np.uint8), size=7, axis=0).astype(bool)
    for li in range(nl):
        design[li], holes[li] = _classify_layer(walls_all[li], nonwall_all[li] | infill_ctx[li], min_hole_px,
                                                any_dep=totf[li] > 0.15)

    ps = print_settings_summary(gm.settings)
    tool_mat = {}
    names = ps.get("filament_name") or []
    types = ps.get("filament_type") or []
    for t in tools:
        nm = names[t] if t < len(names) else ""
        ty = types[t] if t < len(types) else ""
        tool_mat[t] = guess_material(nm, ty)
    vm = VoxelModel(x0=x0, y0=y0, dx=dx, z_bot=z_bot, z_top=z_top, frac=frac, design=design, holes=holes,
                    tool_material=tool_mat, settings=gm.settings, print_summary=ps, source=gm.source,
                    kind="gcode", build_z_known=True, warnings=list(gm.warnings), infill=infill_all & design)
    vm.print_summary["tool_filament"] = {t: ((names[t] if t < len(names) else ""),
                                             (types[t] if t < len(types) else "")) for t in tools}
    vm.keep_largest_component()
    return vm


def guess_material(name: str, ftype: str):
    """Map slicer filament name/type to a library material name (or None)."""
    import re
    s = f"{name} {ftype}".upper()
    m = re.search(r"(\d{2})\s*A\b", s)
    if "TPU" in s or "TPE" in s or "FLEX" in s or m:
        if m:
            return f"TPU_{m.group(1)}A"
        return "TPU_95A"
    if "PETG" in s or "PCTG" in s:
        return "PETG"
    if "PLA" in s:
        return "PLA"
    return None


# ============================================================================ from meshes
def from_bodies(bodies, dx=0.1, dz=None, tool_material=None, source="") -> VoxelModel:
    dz = dz or 0.2
    V = np.concatenate([b.vertices for b in bodies])
    lo, hi = V.min(0), V.max(0)
    pad = 3 * dx
    x0, y0 = lo[0] - pad, lo[1] - pad
    nx = int(np.ceil((hi[0] - lo[0] + 2 * pad) / dx))
    ny = int(np.ceil((hi[1] - lo[1] + 2 * pad) / dx))
    nl = max(1, int(round((hi[2] - lo[2]) / dz)))
    z_bot = lo[2] + np.arange(nl) * dz
    z_top = z_bot + dz
    tools = sorted({b.tool for b in bodies})
    frac = {t: np.zeros((nl, nx, ny), np.uint8) for t in tools}
    for li in range(nl):
        prog.step(li, nl, f"Slicing the mesh: layer {li + 1} of {nl}")
        zc = 0.5 * (z_bot[li] + z_top[li]) + 1e-7
        for b in bodies:
            f = slice_mesh_fill(b.vertices, b.faces, zc, x0, y0, dx, nx, ny)
            if f.any():
                for t in tools:
                    frac[t][li][f] = 255 if t == b.tool else 0
    design = sum(frac[t] > 0 for t in tools).astype(bool)
    holes = np.zeros_like(design)
    for li in range(nl):
        holes[li] = _enclosed_holes(design[li], max(2, int(0.15 / dx ** 2)))
    vm = VoxelModel(x0=x0, y0=y0, dx=dx, z_bot=z_bot, z_top=z_top, frac=frac, design=design, holes=holes,
                    tool_material=dict(tool_material or {}), source=source, kind="mesh",
                    build_z_known=False)
    vm.warnings.append("Unsliced geometry: assumed 100% solid fill and that the file's Z axis is the "
                       "build direction. Load the sliced .gcode.3mf / .gcode for real toolpaths.")
    vm.keep_largest_component()
    return vm


# ============================================================================ export
def _runs(F):
    """Runs of True along the last axis: returns (index tuple of run start, run length)."""
    P = np.pad(F, [(0, 0)] * (F.ndim - 1) + [(1, 1)])
    d = np.diff(P.astype(np.int8), axis=-1)
    st = np.argwhere(d == 1)
    en = np.argwhere(d == -1)
    return st, en[:, -1] - st[:, -1]


def export_stl(vm: VoxelModel, path, tool=None):
    """Write the voxel surface (design, or one tool's material) as a binary STL.
    Coplanar faces are merged into strips to keep the file small."""
    import struct
    occ = vm.design if tool is None else (vm.frac[tool] > 127)
    P = np.pad(occ, 1).astype(np.int8)          # padded (k=z, i=x, j=y)
    zb = np.r_[vm.z_bot, vm.z_top[-1]]
    X = lambda i: vm.x0 + (np.asarray(i) - 1) * vm.dx     # lower edge of padded cell i
    Yc = lambda j: vm.y0 + (np.asarray(j) - 1) * vm.dx
    Zc = lambda k: zb[np.asarray(k) - 1]
    quads = []
    # Z faces (between padded k, k+1), strips along j
    d = np.diff(P, axis=0)
    for sgn in (-1, 1):
        st, ln = _runs(d == sgn)
        k, i, j = st.T
        z = zb[k]
        q = np.stack([np.c_[X(i), Yc(j), z], np.c_[X(i + 1), Yc(j), z],
                      np.c_[X(i + 1), Yc(j + ln), z], np.c_[X(i), Yc(j + ln), z]], 1)
        quads.append(q if sgn == -1 else q[:, ::-1])
    # X faces (between padded i, i+1), strips along j
    d = np.diff(P, axis=1)
    for sgn in (-1, 1):
        st, ln = _runs(d == sgn)
        k, i, j = st.T
        x = vm.x0 + i * vm.dx
        q = np.stack([np.c_[x, Yc(j), Zc(k)], np.c_[x, Yc(j + ln), Zc(k)],
                      np.c_[x, Yc(j + ln), zb[k]], np.c_[x, Yc(j), zb[k]]], 1)
        quads.append(q if sgn == -1 else q[:, ::-1])
    # Y faces (between padded j, j+1), strips along i
    d = np.transpose(np.diff(P, axis=2), (0, 2, 1))      # (k, j, i)
    for sgn in (-1, 1):
        st, ln = _runs(d == sgn)
        k, j, i = st.T
        y = vm.y0 + j * vm.dx
        q = np.stack([np.c_[X(i), y, Zc(k)], np.c_[X(i), y, zb[k]],
                      np.c_[X(i + ln), y, zb[k]], np.c_[X(i + ln), y, Zc(k)]], 1)
        quads.append(q if sgn == -1 else q[:, ::-1])
    Q = np.concatenate([q for q in quads if len(q)])
    tri = np.concatenate([Q[:, [0, 1, 2]], Q[:, [0, 2, 3]]]).astype(np.float32)
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    n /= np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-12)
    rec = np.zeros(len(tri), dtype=np.dtype([("n", "<f4", 3), ("v", "<f4", (3, 3)), ("a", "<u2")]))
    rec["n"] = n
    rec["v"] = tri
    with open(path, "wb") as f:
        f.write(b"softrobot_sim voxel export".ljust(80, b" "))
        f.write(struct.pack("<I", len(tri)))
        f.write(rec.tobytes())
    return len(tri)
