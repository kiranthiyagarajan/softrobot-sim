"""
Sliced file / mesh with [[tendon]] tables -> multi-tendon, multi-segment robot in 3-D.

The part is voxelised and cut into sections exactly as for the planar model (part_model.PartModel);
the sections are then used by the 3-D rod (rod3d.Rod3D) with every tendon at its own position:
a tendon that follows a hole takes the hole's centre in every slice, a tendon with angle_deg / radius
keeps that position. Tendons tied off at the same place form a segment (tendons.py).

Positions in the settings file and in the tendon editor are measured from the robot's centre line in
the part's own slice plane (for a robot printed upright: X and Y of the slicer), so they match the CAD.
"""
from __future__ import annotations

import math

import numpy as np

from .rod3d import Rod3D
from .tdcr3d import Multi3D
from . import tendons as tdn


def hole_list(pm) -> list[dict]:
    """Candidate tendon holes of a part: thin holes off the centre line that start near the base and
    run at least 10 % of the length (proximal segments' holes may stop early), sorted by angle."""
    cfg = pm.cfg["tendons"]
    amax = float(cfg.get("lumen_max_area", 15.0))
    L = pm.length
    out = []
    for v in getattr(pm, "voids", []):
        if v.kind not in ("lumen", "other", "bore"):
            continue
        d = v.centroid_uv - pm.c_uv
        s0 = float(pm.s_edges[v.slices[0]])
        s1 = float(pm.s_edges[min(v.slices[1] + 1, len(pm.s_edges) - 1)])
        if v.mean_area > amax or np.hypot(*d) <= 0.4 or (s1 - s0) < 0.1 * L or s0 > 0.25 * L:
            continue
        out.append(dict(u=float(d[0]), v=float(d[1]), s0=s0, s1=s1, area=float(v.mean_area),
                        angle=float(math.degrees(math.atan2(d[1], d[0])) % 360.0),
                        radius=float(np.hypot(*d)), void=v))
    out.sort(key=lambda h: (round(h["angle"], 1), h["radius"]))
    for i, h in enumerate(out):
        h["index"] = i + 1
    return out


def _hole_path(pm, void):
    """(n_slices, 2) centre of the hole in the section frame (Ysec, Zsec), held constant outside it."""
    ns = len(pm.thick)
    out = np.full((ns, 2), np.nan)
    for k in range(ns):
        m = void.mask[k]
        if m.any():
            w = pm.cell[m]
            out[k] = [(pm.Ysec[m] * w).sum() / w.sum(), (pm.Zsec[m] * w).sum() / w.sum()]
    good = ~np.isnan(out[:, 0])
    idx = np.nonzero(good)[0]
    for c in range(2):
        out[:, c] = np.interp(np.arange(ns), idx, out[idx, c])
    return out


class Part3DModel(Multi3D):
    """A PartModel driven by explicit tendons. Attributes not defined here (vm, info, s_edges, tool_mat,
    lumens, ...) come from the PartModel, so the server's part views keep working."""

    def __init__(self, pm):
        self.pm = pm
        cfg = pm.cfg
        tc = cfg["tendons"]
        self.L = pm.length
        self.holes = hole_list(pm)
        dflt = tdn.defaults_from(tc, tc.get("max_force", 30.0))
        dflt["knot_diameter"] = float(tc.get("knot_diameter", 2.0))
        self.tendons, warn = tdn.parse(cfg.get("tendon") or [], self.L, dflt, holes=self.holes)
        if not self.tendons:
            raise ValueError("no [[tendon]] tables")
        b0, b1 = float(pm.b[0]), float(pm.b[1])
        for t in self.tendons:                 # editor frame (part u, v) -> rod section frame
            if t.hole is not None:
                t.path = _hole_path(pm, self.holes[t.hole - 1]["void"])
                t.y, t.z = float(t.path[0, 0]), float(t.path[0, 1])
            else:
                t.y, t.z = t.u * b0 + t.v * b1, -t.u * b1 + t.v * b0
                k = 0
                iu = int(np.argmin(np.abs(pm.U - (t.u + pm.c_uv[0]))))
                iv = int(np.argmin(np.abs(pm.V - (t.v + pm.c_uv[1]))))
                if pm.D[k, iu, iv]:
                    warn.append(f"tendon '{t.name}' at ({t.u:.1f}, {t.v:.1f}) mm runs through solid material at "
                                "the base; it is modelled as if a hole were there")
        self.dir_offset = math.degrees(math.atan2(b1, b0))
        self.segments = tdn.segments(self.tendons, self.L)
        self.warnings = [w for w in pm.warnings if not w.startswith("No tendon lumen detected")] + warn
        self.warnings += tdn.check_segments(self.segments, self.tendons)
        if self.segments[-1]["s_end"] < self.L - 1.0:
            self.warnings.append(f"No tendon reaches the tip: the last {self.L - self.segments[-1]['s_end']:.0f} mm "
                                 "are passive.")
        self.ctx = pm.ctx
        ds = float(np.max(pm.thick)) * (1 + 1e-9)
        self.rod = Rod3D(pm.elements, float(cfg["loads"].get("base_angle_deg", 90.0)), ds_max=ds)
        self.name = pm.vm.path.name if getattr(pm.vm, "path", None) else "part"
        self.steps_default = int(cfg["loads"].get("steps", 25))
        self.anchor_material = pm.soft
        self._finish_tendons()

    def __getattr__(self, k):                 # everything else from the PartModel
        if k == "pm":
            raise AttributeError(k)
        return getattr(self.pm, k)

    def describe(self):
        lines = [self.pm.describe(),
                 f"3-D tendon model: {len(self.tendons)} tendon(s), {len(self.segments)} segment(s)"]
        for sg in self.segments:
            lines.append(f"  segment {sg['index'] + 1}: anchored at {sg['s_end']:.1f} mm, max {sg['max_force']:g} N; "
                         + ", ".join(f"{self.tendons[i].name} " + (f"(hole {self.tendons[i].hole})" if self.tendons[i].hole
                                     else f"at {self.tendons[i].angle:.0f} deg / r={self.tendons[i].radius:.1f} mm")
                                     for i in sg["tendon_ids"]))
        return "\n".join(lines)


def build_part_models(pm):
    """(model, study) for a PartModel: the 3-D tendon model when [[tendon]] tables are given."""
    from .part_study import PartStudy
    if pm.type == "tdcr" and pm.cfg.get("tendon"):
        model = Part3DModel(pm)
        try:
            study = PartStudy(pm)              # planar view, used by the print-settings study
        except ValueError:
            study = None
        return model, study
    return pm, PartStudy(pm)
