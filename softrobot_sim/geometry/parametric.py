"""
Parametric design generators -> VoxelModel (same pipeline as sliced files).

Use them to explore designs quickly and to export STL (one file per material)
for slicing; then re-run the simulation on the *sliced* file.

TDCR  : printed upright (robot axis = build Z), bending toward build +X.
PneuNet / continuous-chamber bending actuator : printed base-down
        (robot axis = build X, strain-limiting layer on the bed, chambers above).
"""
from __future__ import annotations

import numpy as np

from .voxel import VoxelModel, _enclosed_holes


def _grid(xr, yr, dx):
    nx = int(np.ceil((xr[1] - xr[0]) / dx)); ny = int(np.ceil((yr[1] - yr[0]) / dx))
    xs = xr[0] + (np.arange(nx) + 0.5) * dx
    ys = yr[0] + (np.arange(ny) + 0.5) * dx
    X, Y = np.meshgrid(xs, ys, indexing="ij")
    return X, Y, nx, ny


def _finish(frac_bool, x0, y0, dx, z_bot, z_top, tool_material, source):
    tools = sorted(frac_bool)
    frac = {t: (frac_bool[t] * 255).astype(np.uint8) for t in tools}
    design = np.zeros(frac_bool[tools[0]].shape, bool)
    for t in tools:
        design |= frac_bool[t]
    holes = np.zeros_like(design)
    for k in range(design.shape[0]):
        holes[k] = _enclosed_holes(design[k], 2)
    return VoxelModel(x0=x0, y0=y0, dx=dx, z_bot=z_bot, z_top=z_top, frac=frac, design=design,
                      holes=holes, tool_material=tool_material, source=source, kind="parametric",
                      build_z_known=True)


def tdcr_voxels(d: dict, dx=0.1, dz=0.2) -> VoxelModel:
    g, bb, td = d["geometry"], d["backbone"], d["tendons"]
    L = float(g["length"])
    layout = g.get("layout", "uniform")
    shape = bb.get("shape", "rect")
    H = float(bb.get("height", bb.get("diameter", 8)))
    W = float(bb.get("width", bb.get("diameter", 8)))
    R = 0.5 * max(H, W)
    if layout == "disks":
        R = max(R, 0.5 * float(d["disks"]["diameter"]))
    X, Y, nx, ny = _grid((-R - 0.3, R + 0.3), (-R - 0.3, R + 0.3), dx)
    # section coords: y_sec = X (bending), z_sec = Y
    if shape == "rect":
        bb_m = (np.abs(X) <= H / 2) & (np.abs(Y) <= W / 2)
    elif shape == "circle":
        bb_m = X ** 2 + Y ** 2 <= (H / 2) ** 2
    elif shape == "tube":
        bb_m = (X ** 2 + Y ** 2 <= (H / 2) ** 2) & (X ** 2 + Y ** 2 > (bb["inner_diameter"] / 2) ** 2)
    else:
        raise ValueError(shape)
    r_t, hd = float(td["offset"]), float(td.get("hole_diameter", 1.2))
    holes = (X - r_t) ** 2 + Y ** 2 <= (hd / 2) ** 2
    if td.get("antagonist", True):
        holes |= (X + r_t) ** 2 + Y ** 2 <= (hd / 2) ** 2
    nl = int(round(L / dz))
    zb = np.arange(nl) * dz
    zc = zb + dz / 2
    t0 = np.zeros((nl, nx, ny), bool)
    t1 = np.zeros((nl, nx, ny), bool)
    for k, z in enumerate(zc):
        m = bb_m.copy()
        if layout == "notched":
            nt = d["notches"]
            p, w, dep = float(nt["pitch"]), float(nt["width"]), float(nt["depth"])
            rr = float(nt.get("root_radius", w / 2))
            start = float(nt.get("start", p)); endm = float(nt.get("end_margin", p / 2))
            centers = np.arange(start, L - endm + 1e-9, p)
            j = np.argmin(np.abs(centers - z)) if len(centers) else 0
            if len(centers) and abs(z - centers[j]) <= w / 2:
                side = nt.get("side", "both")
                if side == "alternating":
                    side = "tendon" if j % 2 == 0 else "opposite"
                # U-notch: depth reduced near the walls by the root radius
                dz_ = abs(z - centers[j])
                rr_eff = min(rr, w / 2)
                extra = 0.0
                if dz_ > w / 2 - rr_eff:
                    extra = rr_eff - np.sqrt(max(rr_eff ** 2 - (dz_ - (w / 2 - rr_eff)) ** 2, 0))
                dd = dep - extra
                if side in ("both", "tendon"):
                    m &= ~(X > H / 2 - dd)
                if side in ("both", "opposite"):
                    m &= ~(X < -H / 2 + dd)
        m &= ~holes
        t0[k] = m
        if layout == "disks":
            dk = d["disks"]
            p, t = float(dk["pitch"]), float(dk["thickness"])
            ph = (z % p)
            if ph >= p - t and z > p - t - 1e-9:
                disk = (X ** 2 + Y ** 2 <= (float(dk["diameter"]) / 2) ** 2) & ~holes & ~m
                t1[k] = disk
    fb = {0: t0}
    tm = {0: bb["material"]}
    if layout == "disks":
        if d["disks"]["material"] == bb["material"]:
            t0 |= t1
        else:
            fb[1] = t1
            tm[1] = d["disks"]["material"]
    return _finish(fb, -R - 0.3, -R - 0.3, dx, zb, zb + dz, tm, f"parametric TDCR '{d.get('name','')}'")


def pneumatic_voxels(d: dict, dx=0.1, dz=0.2) -> VoxelModel:
    b = d["body"]
    sll = d.get("strain_limit", {})
    nC = int(b["n_chambers"])
    Lc = float(b["chamber_length"]); tw = float(b["wall_between"]); gap = float(b.get("gap", 0.0))
    wc, hc = float(b["cavity_width"]), float(b["cavity_height"])
    tt, ts, tb = float(b["wall_top"]), float(b["wall_side"]), float(b["base"])
    rc = float(b.get("corner_radius", 0.5))
    cap0, cap1 = float(b.get("base_cap", 6.0)), float(b.get("tip_cap", 3.0))
    ch_w, ch_h = float(b.get("channel_width", 2.0)), float(b.get("channel_height", 1.0))
    t_sll = float(sll.get("thickness", 0.0)) if sll.get("material", "none") != "none" else 0.0
    Wout = wc + 2 * ts
    # axial layout (x)
    segs = [("cap", cap0)]
    for i in range(nC):
        if gap > 0:
            segs += [("wall", tw), ("cav", Lc), ("wall", tw)]
            if i < nC - 1:
                segs.append(("gap", gap))
        else:
            segs += [("wall", tw), ("cav", Lc)]
    if gap <= 0:
        segs.append(("wall", tw))
    segs.append(("cap", cap1))
    Ltot = sum(s[1] for s in segs)
    edges = np.cumsum([0] + [s[1] for s in segs])
    Htot = t_sll + tb + hc + tt
    nl = int(round(Htot / dz))
    zb = np.arange(nl) * dz
    zc = zb + dz / 2
    X, Y, nx, ny = _grid((-0.3, Ltot + 0.3), (-Wout / 2 - 0.3, Wout / 2 + 0.3), dx)
    kind = np.full(X.shape, "", dtype=object)
    for (kd, _), a, bnd in zip(segs, edges[:-1], edges[1:]):
        kind[(X >= a) & (X < bnd)] = kd
    inside_w = np.abs(Y) <= Wout / 2
    t0 = np.zeros((nl, nx, ny), bool)
    t1 = np.zeros((nl, nx, ny), bool)
    z_base_top = t_sll + tb
    z_cav_top = z_base_top + hc
    # rounded-corner cavity test in (y, z)
    def in_cavity(yv, z):
        if not (z_base_top <= z <= z_cav_top):
            return np.zeros_like(yv, bool)
        cz = np.clip(z, z_base_top + rc, z_cav_top - rc)
        cy = np.clip(yv, -wc / 2 + rc, wc / 2 - rc)
        return (np.abs(yv) <= wc / 2) & ((yv - cy) ** 2 + (z - cz) ** 2 <= rc ** 2)
    # air channel runs inside the base (sealed above in gaps/walls) and opens into each chamber floor
    chan_z = (t_sll + max(0.4, (tb - ch_h) / 2), t_sll + max(0.4, (tb - ch_h) / 2) + ch_h)
    if chan_z[1] > z_base_top - 0.4:
        raise ValueError("base too thin for the air channel: need base >= channel_height + 0.8 mm")
    for k, z in enumerate(zc):
        if z < t_sll:
            t1[k] = inside_w & (kind != "")
            continue
        solid = inside_w & (kind != "")
        if z > z_base_top:
            solid &= (kind != "gap")
        cav = in_cavity(Y, z) & (kind == "cav")
        solid &= ~cav
        if ch_h > 0 and chan_z[0] <= z <= chan_z[1]:
            chan = (np.abs(Y) <= ch_w / 2) & (X > 0) & (X < edges[-2])   # inlet open at the base end
            solid &= ~chan
        if ch_h > 0 and chan_z[1] < z <= z_base_top:
            port = (np.abs(Y) <= ch_w / 2) & (kind == "cav")               # port into the chamber floor
            solid &= ~port
        t0[k] = solid
    fb = {0: t0}
    tm = {0: b["material"]}
    if t_sll > 0:
        if sll["material"] == b["material"]:
            t0 |= t1
        else:
            fb[1] = t1; tm[1] = sll["material"]
    return _finish(fb, -0.3, -Wout / 2 - 0.3, dx, zb, zb + dz, tm, f"parametric actuator '{d.get('name','')}'")
