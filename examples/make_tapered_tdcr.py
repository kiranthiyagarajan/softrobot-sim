"""
Writes examples/files/tdcr_tapered_2seg.stl: a tapered, two-segment TPU tendon-driven robot.

    python examples/make_tapered_tdcr.py [--length 120] [--r-base 5.5] [--r-tip 3.0] [--out FILE]

The robot is a solid cone frustum (radius r_base at the clamp, r_tip at the tip) with six tendon
holes that converge with the taper (each at 60 % of the local radius):
  - segment 1: holes at 0 / 120 / 240 deg, blind, ending at 65 mm (the tendons are tied off there),
  - segment 2: holes at 60 / 180 / 300 deg, open at the tip.
Robot axis = file Z, clamped end at Z = 0. The mesh is closed (watertight), so it can also be
sliced and printed. The settings next to it (tdcr_tapered_2seg.toml) define the six tendons.

Only numpy and scipy are needed. Use it as a template for your own generated geometry.
"""
from __future__ import annotations

import argparse
import math
import struct
from pathlib import Path

import numpy as np
from scipy.spatial import Delaunay

HOLE_R = 0.5          # mm, tendon hole radius (1.0 mm diameter)
RATIO = 0.6           # hole offset / local outer radius
N_OUT, N_HOLE = 128, 24


def ring(c, r, n, z):
    t = np.linspace(0, 2 * np.pi, n, endpoint=False)
    return np.column_stack([c[0] + r * np.cos(t), c[1] + r * np.sin(t), np.full(n, z)])


def side(lo, hi, flip=False):
    """Ruled surface between two rings with the same number of points (exact for linear tapers)."""
    n, tris = len(lo), []
    for j in range(n):
        a, b, c, d = lo[j], lo[(j + 1) % n], hi[j], hi[(j + 1) % n]
        t1, t2 = (a, b, d), (a, d, c)
        tris += [t1[::-1], t2[::-1]] if flip else [t1, t2]
    return tris


def cap(outer, holes, up):
    """Disk `outer` minus the hole rings, triangulated (Delaunay on the boundary points, triangles
    inside a hole dropped). up = normal along +Z."""
    pts = np.vstack([outer] + holes)
    tri = Delaunay(pts[:, :2]).simplices
    keep = []
    for t in tri:
        c = pts[t, :2].mean(axis=0)
        if any(np.hypot(*(c - h[:, :2].mean(axis=0))) < HOLE_R for h in holes):
            continue
        p = pts[t]
        nz = np.cross(p[1] - p[0], p[2] - p[0])[2]
        keep.append(p if (nz > 0) == up else p[::-1])
    return keep


def build(L=120.0, r_base=5.5, r_tip=3.0, anchor1=65.0):
    R = lambda z: r_base + (r_tip - r_base) * z / L
    hole_c = lambda ang, z: (RATIO * R(z) * math.cos(math.radians(ang)), RATIO * R(z) * math.sin(math.radians(ang)))
    tris = side(ring((0, 0), r_base, N_OUT, 0.0), ring((0, 0), r_tip, N_OUT, L))          # outer surface
    base_holes, tip_holes = [], []
    for ang in (0, 120, 240):                                                           # segment 1, blind
        lo, hi = ring(hole_c(ang, 0), HOLE_R, N_HOLE, 0.0), ring(hole_c(ang, anchor1), HOLE_R, N_HOLE, anchor1)
        tris += side(lo, hi, flip=True)
        tris += [(hi[(j + 1) % N_HOLE], hi[j], hi.mean(axis=0)) for j in range(N_HOLE)]   # hole end, faces -Z
        base_holes.append(lo)
    for ang in (60, 180, 300):                                                          # segment 2, through
        lo, hi = ring(hole_c(ang, 0), HOLE_R, N_HOLE, 0.0), ring(hole_c(ang, L), HOLE_R, N_HOLE, L)
        tris += side(lo, hi, flip=True)
        base_holes.append(lo)
        tip_holes.append(hi)
    tris += cap(ring((0, 0), r_base, N_OUT, 0.0), base_holes, up=False)
    tris += cap(ring((0, 0), r_tip, N_OUT, L), tip_holes, up=True)
    return np.array(tris, float)


def check_closed(T):
    """Every edge shared by exactly two triangles, in opposite directions."""
    key = lambda p: tuple(np.round(p, 6))
    edges = {}
    for t in T:
        for i in range(3):
            e = (key(t[i]), key(t[(i + 1) % 3]))
            edges[e] = edges.get(e, 0) + 1
    bad = [e for e, n in edges.items() if n != 1 or edges.get((e[1], e[0]), 0) != 1]
    return len(bad) == 0, len(bad)


def write_stl(T, path):
    buf = bytearray(b"tapered two-segment TDCR (examples/make_tapered_tdcr.py)".ljust(80, b" "))
    buf += struct.pack("<I", len(T))
    for t in T:
        n = np.cross(t[1] - t[0], t[2] - t[0])
        n = n / (np.linalg.norm(n) or 1.0)
        buf += struct.pack("<12fH", *n, *t.ravel(), 0)
    Path(path).write_bytes(bytes(buf))


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[1])
    ap.add_argument("--length", type=float, default=120.0)
    ap.add_argument("--r-base", type=float, default=5.5)
    ap.add_argument("--r-tip", type=float, default=3.0)
    ap.add_argument("--out", default=str(Path(__file__).parent / "files" / "tdcr_tapered_2seg.stl"))
    a = ap.parse_args()
    T = build(a.length, a.r_base, a.r_tip)
    ok, nbad = check_closed(T)
    write_stl(T, a.out)
    print(f"wrote {a.out}: {len(T)} triangles, " + ("closed mesh" if ok else f"NOT closed ({nbad} open edges)"))
