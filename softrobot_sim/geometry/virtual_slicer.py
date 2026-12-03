"""
Virtual slicer: re-create the printed material of a part for other wall / infill settings
without running the slicer again.

Input is a VoxelModel (from a sliced file, a mesh or a parametric design). Its *design* region
(outer shape, minus lumens / chambers) and the extruder of each region are kept; the deposited
material is regenerated per layer like a slicer does:

  1. perimeters: `wall_loops` beads inward from every outer and hole boundary
     (outer wall width + (n-1) inner-wall spacings),
  2. top / bottom shells: solid for `top_layers` below and `bottom_layers` above any exposed
     horizontal surface (part ends, notch faces, chamber floors and ceilings),
  3. sparse infill regions smaller than `min_sparse_area` become solid (slicer behaviour),
  4. the rest gets the sparse infill pattern at the requested density, anchored to the bed
     coordinates like the slicer's toolpaths (grid, rectilinear, triangles, honeycomb, gyroid,
     cubic, aligned rectilinear, concentric).

Not modelled: seams, gap fill details, bridging, ironing, per-feature overlaps. Compare against
the real sliced file for your part with `compare_fill` (the study reports this as the baseline).
"""
from __future__ import annotations

import copy
import math

import numpy as np
from scipy import ndimage

from ..infill import canonical, VIRTUAL_PATTERNS, label as pattern_label

_SPACING_CACHE = {}
# coverage of partly filled pixels (measured on Bambu Studio TPU slices rasterised at 0.1 mm):
EDGE_FILL = 160     # outermost pixel ring of a perimeter (rounded bead side), ~0.62
ANCHOR_FILL = 180   # infill-anchor strip along the inner perimeter, ~0.7


# ============================================================================ pattern masks
def _lines(X, Y, theta_deg, s, w, offset=0.0):
    th = math.radians(theta_deg)
    d = np.mod(X * math.cos(th) + Y * math.sin(th) + offset, s)
    return np.minimum(d, s - d) < 0.5 * w


def _hex_walls(X, Y, R, w):
    """Flat-top hexagon tiling, circumradius R; True on the walls (width w)."""
    inr = 0.5 * math.sqrt(3.0) * R
    best = np.full(X.shape, np.inf)
    for ox, oy in ((0.0, 0.0), (1.5 * R, inr)):
        cx = np.round((X - ox) / (3.0 * R)) * 3.0 * R + ox
        cy = np.round((Y - oy) / (2.0 * inr)) * 2.0 * inr + oy
        px, py = X - cx, Y - cy
        # hexagon "inradius norm" for a flat-top hexagon
        n = np.maximum(np.abs(py), np.abs(0.5 * math.sqrt(3.0) * px) + 0.5 * np.abs(py))
        best = np.minimum(best, n)
    return best > inr - 0.5 * w


def _gyroid(X, Y, z, a, w):
    k = 2.0 * math.pi / a
    x, y, zz = k * X, k * Y, k * z
    f = np.sin(x) * np.cos(y) + np.sin(y) * np.cos(zz) + np.sin(zz) * np.cos(x)
    gx = np.cos(x) * np.cos(y) - np.sin(zz) * np.sin(x)
    gy = -np.sin(x) * np.sin(y) + np.cos(y) * np.cos(zz)
    gz = -np.sin(y) * np.sin(zz) + np.cos(zz) * np.cos(x)
    g = np.sqrt(gx * gx + gy * gy + gz * gz) * k
    return np.abs(f) / np.maximum(g, 1e-9) < 0.5 * w


def pattern_mask(pattern, X, Y, z, layer, s, w, direction=45.0):
    """Infill pattern (True = bead) for one layer; s = pattern spacing parameter."""
    p = canonical(pattern)
    if p == "rectilinear":
        return _lines(X, Y, direction + 90.0 * (layer % 2), s, w)
    if p == "aligned_rectilinear":
        return _lines(X, Y, direction, s, w)
    if p == "grid":
        return _lines(X, Y, direction, s, w) | _lines(X, Y, direction + 90.0, s, w)
    if p == "triangles":
        return (_lines(X, Y, direction, s, w) | _lines(X, Y, direction + 60.0, s, w)
                | _lines(X, Y, direction + 120.0, s, w))
    if p == "cubic":
        sh = z / math.sqrt(2.0)          # cube standing on a corner: planes shift z/sqrt(2) per mm
        return (_lines(X, Y, direction, s, w, sh) | _lines(X, Y, direction + 60.0, s, w, -sh)
                | _lines(X, Y, direction + 120.0, s, w, sh))
    if p == "honeycomb":
        return _hex_walls(X, Y, s, w)
    if p == "gyroid":
        return _gyroid(X, Y, z, s, w)
    raise ValueError(f"pattern '{pattern}' is not available in the virtual slicer "
                     f"(available: {', '.join(VIRTUAL_PATTERNS)})")


def _initial_spacing(p, rho, w):
    if p in ("rectilinear", "aligned_rectilinear"):
        return w / rho
    if p == "grid":
        return w / (1 - (1 - rho) ** 0.5)
    if p in ("triangles", "cubic"):
        return w / (1 - (1 - rho) ** (1 / 3))
    if p == "honeycomb":
        return 2 * w / (math.sqrt(3) * rho)
    if p == "gyroid":
        return 3.09 * w / rho
    if p == "concentric":
        return w / rho
    raise ValueError(p)


def pattern_spacing(pattern, rho, w, dx, lh=0.2, direction=45.0):
    """Spacing that gives the requested area density on the pixel grid (calibrated on a patch)."""
    p = canonical(pattern)
    key = (p, round(rho, 4), round(w, 4), round(dx, 4), round(lh, 4), direction)
    if key in _SPACING_CACHE:
        return _SPACING_CACHE[key]
    s = _initial_spacing(p, rho, w)
    if p != "concentric":
        L = max(20.0, 6 * s)
        g = (np.arange(int(L / dx)) + 0.5) * dx
        X, Y = np.meshgrid(g, g, indexing="ij")
        for _ in range(4):
            cov = np.mean([pattern_mask(p, X, Y, (k + 0.5) * lh, k, s, w, direction).mean() for k in range(6)])
            if cov <= 0:
                break
            s *= cov / rho
    _SPACING_CACHE[key] = s
    return s


# ============================================================================ regions
def _tool_map(vm):
    """Extruder index for every design voxel (nearest deposited material decides inside pores)."""
    tools = sorted(vm.frac)
    D = vm.design
    if len(tools) == 1:
        return np.where(D, tools[0], -1), tools
    stack = np.stack([vm.frac[t] for t in tools])
    dep = stack.max(0) > 40
    dom = np.asarray(tools)[np.argmax(stack, axis=0)]
    T = np.full(D.shape, -1, int)
    for li in range(D.shape[0]):
        if not D[li].any():
            continue
        d = dep[li]
        if not d.any():
            T[li][D[li]] = tools[0]
            continue
        _, (ix, iy) = ndimage.distance_transform_edt(~d, return_indices=True)
        t_l = dom[li][ix, iy]
        T[li] = np.where(D[li], t_l, -1)
    return T, tools


def _num(v, default):
    try:
        if isinstance(v, (list, tuple)):
            v = v[0]
        s = str(v).strip().strip("%")
        return float(s) if s not in ("", "nan", "None") else default
    except (TypeError, ValueError):
        return default


def defaults_from(vm):
    """Current print settings of a voxel model (sliced file) with slicer-like fallbacks."""
    st = vm.settings or {}
    ps = vm.print_summary or {}
    lh = float(np.median(vm.layer_h))
    return {
        "wall_loops": int(_num(st.get("wall_loops", ps.get("wall_loops")), 2)),
        "infill_pct": _num(st.get("sparse_infill_density", ps.get("infill_density_pct")), 15.0),
        "pattern": canonical(st.get("sparse_infill_pattern") or ps.get("infill_pattern") or "grid"),
        "top_layers": int(_num(st.get("top_shell_layers"), max(3, round(0.8 / lh)))),
        "bottom_layers": int(_num(st.get("bottom_shell_layers"), max(3, round(0.6 / lh)))),
        "outer_wall_width": _num(st.get("outer_wall_line_width"), 0.42),
        "inner_wall_width": _num(st.get("inner_wall_line_width"), 0.45),
        "infill_width": _num(st.get("sparse_infill_line_width"), 0.45),
        "infill_direction": _num(st.get("infill_direction"), 45.0),
        "min_sparse_area": _num(st.get("minimum_sparse_infill_area"), 15.0),
        # infill anchors (Bambu/Orca/Prusa join infill line ends along the inner perimeter;
        # on small robot cross-sections they form an almost continuous extra loop)
        "anchor_max": _num(st.get("sparse_infill_anchor_max", st.get("infill_anchor_max")), 20.0),
        "layer_height": lh,
    }


# ============================================================================ main
def reslice(vm, wall_loops=None, infill_pct=None, pattern=None, top_layers=None, bottom_layers=None,
            outer_wall_width=None, inner_wall_width=None, infill_width=None, infill_direction=None,
            min_sparse_area=None, anchor_max=None):
    """Return a new VoxelModel printed with the given settings (None = keep the file's setting)."""
    d = defaults_from(vm)
    for k, v in dict(wall_loops=wall_loops, infill_pct=infill_pct, pattern=pattern, top_layers=top_layers,
                     bottom_layers=bottom_layers, outer_wall_width=outer_wall_width,
                     inner_wall_width=inner_wall_width, infill_width=infill_width,
                     infill_direction=infill_direction, min_sparse_area=min_sparse_area,
                     anchor_max=anchor_max).items():
        if v is not None:
            d[k] = v
    pat = canonical(d["pattern"])
    rho = max(0.0, min(100.0, float(d["infill_pct"]))) / 100.0
    n_w = max(0, int(d["wall_loops"]))
    lh = d["layer_height"]
    # perimeter band: outer bead + inner beads at extrusion spacing (width - h (1 - pi/4))
    sp_in = d["inner_wall_width"] - lh * (1 - math.pi / 4)
    band = 0.0 if n_w == 0 else d["outer_wall_width"] + (n_w - 1) * sp_in
    w_inf = d["infill_width"]
    dx = vm.dx
    D = vm.design
    nl, nx, ny = D.shape
    T, tools = _tool_map(vm)
    X, Y = np.meshgrid(vm.x0 + (np.arange(nx) + 0.5) * dx, vm.y0 + (np.arange(ny) + 0.5) * dx, indexing="ij")
    zc = 0.5 * (vm.z_bot + vm.z_top)

    # exposed horizontal surfaces -> top / bottom shells
    kt, kb = int(d["top_layers"]), int(d["bottom_layers"])
    covered_above = np.ones_like(D)
    for j in range(1, kt + 1):
        sh = np.zeros_like(D)
        sh[:-j] = D[j:]
        covered_above &= sh
    covered_below = np.ones_like(D)
    for j in range(1, kb + 1):
        sh = np.zeros_like(D)
        sh[j:] = D[:-j]
        covered_below &= sh
    skin = D & ~(covered_above & covered_below)

    s_pat = None
    if rho > 0 and pat != "concentric":
        s_pat = pattern_spacing(pat, rho, w_inf, dx, lh, d["infill_direction"])
    min_px = d["min_sparse_area"] / (dx * dx)

    frac = {t: np.zeros(D.shape, np.uint8) for t in tools}
    infill = np.zeros(D.shape, bool)
    anchor_vol = {t: 0.0 for t in tools}
    for li in range(nl):
        if not D[li].any():
            continue
        pmask = None
        for t in tools:
            R = T[li] == t
            if not R.any():
                continue
            # distance to the region boundary (pad: the array border counts as outside)
            edge = ndimage.distance_transform_edt(np.pad(R, 1))[1:-1, 1:-1] * dx - 0.5 * dx
            wall = R & (edge < band)
            inner = R & ~wall & ~skin[li]
            solid = R & (wall | skin[li])
            if inner.any():
                lab, n = ndimage.label(inner)
                if n:
                    sizes = np.bincount(lab.ravel())
                    small = sizes < min_px
                    small[0] = False
                    solid |= small[lab]
                    inner &= ~small[lab]
            sparse = np.zeros_like(R)
            anchor = np.zeros_like(R)
            if inner.any() and rho > 0:
                if rho >= 0.999:
                    solid |= inner
                elif pat == "concentric":
                    s = w_inf / rho
                    dist = edge - band
                    sparse = inner & (np.mod(dist, s) < w_inf)
                else:
                    if pmask is None:
                        pmask = pattern_mask(pat, X, Y, zc[li], li, s_pat, w_inf, d["infill_direction"])
                    sparse = inner & pmask
                    if d["anchor_max"] > 0:
                        # anchors run along the inner perimeter, stacked layer on layer (not sparse)
                        anchor = inner & ~sparse & (edge < band + w_inf)
            f = np.where(solid | sparse, 255, 0)
            # outermost pixel ring: the rounded side of the bead only partly covers it
            f = np.where(R & (edge < 0.5 * dx) & (f > 0), np.minimum(f, EDGE_FILL), f)
            frac[t][li] = f.astype(np.uint8)
            infill[li] |= sparse
            # anchors: counted as printed material, not as stiffness (comparison with real Bambu
            # slices: adding them as solid over-predicts section stiffness by 8-25 %)
            anchor_vol[t] += float(anchor.sum()) * ANCHOR_FILL / 255.0 * dx * dx * vm.layer_h[li]
    out = copy.copy(vm)
    out.frac = frac
    out.infill = infill
    out.kind = "virtual"
    out.settings = dict(vm.settings or {})
    out.settings.update({"wall_loops": str(n_w), "sparse_infill_density": f"{100*rho:g}%",
                         "sparse_infill_pattern": pat})
    out.print_summary = dict(vm.print_summary or {})
    out.print_summary.update({"wall_loops": n_w, "infill_density_pct": round(100 * rho, 2), "infill_pattern": pat,
                              "line_width": d["outer_wall_width"]})
    out.virtual = dict(d, pattern=pat, infill_pct=round(100 * rho, 2), wall_loops=n_w)
    out.extra_volume = anchor_vol
    out.source = f"{vm.source} [virtual: {pattern_label(pat)} {100*rho:g}%, {n_w} walls]"
    out.warnings = list(vm.warnings)
    return out


def material_volume(vm):
    """Printed volume per extruder [mm^3]."""
    v = {}
    lh = vm.layer_h[:, None, None]
    for t, f in vm.frac.items():
        v[t] = float((f.astype(np.float32) / 255.0 * lh).sum() * vm.dx * vm.dx)
        v[t] += float(getattr(vm, "extra_volume", {}).get(t, 0.0))
    return v


def compare_fill(a, b):
    """Fraction of design voxels where the two models agree (deposited vs not) + mean fills."""
    D = a.design & b.design
    fa = a.total_fill() > 0.5
    fb = b.total_fill() > 0.5
    return {"agree": float((fa == fb)[D].mean()), "fill_a": float(a.total_fill()[D].mean()),
            "fill_b": float(b.total_fill()[D].mean())}
