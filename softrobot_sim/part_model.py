"""
Printed part (voxel model from a sliced file / mesh) -> Cosserat rod model.

Steps
  1. choose robot axis (auto: longest dimension) and the clamped (base) end
  2. cut the part into thin slices perpendicular to the axis (= cross-sections)
  3. find 3-D connected voids: tendon lumens (long, thin, run the whole length)
     vs. pressurised chambers (large, closed) vs. bores
  4. bending direction from the active tendon lumen / chamber offset
  5. per slice: fill-fraction maps per material -> Section, contact fibers for
     gaps that can close, notch-root Kt from the measured profile, stacked
     multi-material interfaces, tendon offset, pressurised area
  6. layer-plane normal in body axes from the build direction
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np
from scipy import ndimage

from .materials import get_material, get_interface
from .section import Section
from .rod import Rod, Element, LoadCase, Tendon
from .failure import PrintContext, kt_notch_bending, kt_inner_corner, layer_normal_for
from .analysis import run_sweep, find_limits
from . import progress as prog


DEFAULT_CFG = {
    "part": {"type": "tdcr", "process": "fdm", "axis": "auto", "base": "min", "clamp_length": 0.0,
             "slice_thickness": 0.4, "voxel": 0.1, "object": "", "print_orientation": "auto",
             "contact_window": 8.0},
    "materials": {},
    "tendons": {"active": "auto", "bend_direction": "auto", "friction_mu": 0.1, "max_force": 30.0,
                "antagonist_pretension": 0.0, "tip_anchor_thickness": 2.0, "knot_diameter": 2.0,
                "lumen_max_area": 15.0},
    "pneumatic": {"max_pressure_kPa": 100.0, "corner_radius": 0.2, "bend_direction": "auto"},
    "loads": {"steps": 25, "tip_force": [0.0, 0.0], "gravity": False, "base_angle_deg": 90.0},
}


def merge_cfg(user: dict | None) -> dict:
    import copy
    cfg = copy.deepcopy(DEFAULT_CFG)
    for sec, vals in (user or {}).items():
        if isinstance(vals, dict):
            cfg.setdefault(sec, {}).update(vals)
        else:
            cfg[sec] = vals
    return cfg


_AXV = {"x": 1, "y": 2, "z": 0}   # voxel array axis index for build axis


@dataclass
class Void:
    kind: str                 # lumen | bore | cavity | other
    slices: tuple             # (first, last) slice index
    span_frac: float
    mean_area: float
    centroid_uv: np.ndarray
    mask: np.ndarray = None   # (ns, nu, nv) bool


class PartModel:
    def __init__(self, vm, cfg: dict | None = None, material_overrides=None):
        self.vm = vm
        self.cfg = merge_cfg(cfg)
        self.warnings = list(vm.warnings)
        self.info = {}
        pc = self.cfg["part"]
        self.type = pc["type"].lower()
        from . import registry
        self.robot = registry.robot_type(self.type)
        if not self.robot.part_pipeline:
            raise ValueError(f"[part] type = '{self.type}' cannot be analysed from a sliced file or mesh "
                             f"(use one of: {', '.join(registry.part_types())})")
        self.process = registry.process(pc.get("process"))
        self._materials(material_overrides or {})
        self._orient()
        self._slices()
        with prog.stage(0.0, 0.3, "Finding holes and chambers"):
            self._voids()
        self._frame()
        with prog.stage(0.3, 1.0, "Building cross-sections"):
            self._build_sections()
        self._ctx()
        self.rod = Rod(self.elements, base_angle_deg=float(self.cfg["loads"].get("base_angle_deg", 90.0)),
                       ds_max=10.0)   # one integration step per slice element

    # ------------------------------------------------------------------ materials
    def _materials(self, overrides):
        # [materials] keys are 1-based extruder numbers as shown in the slicer ("1", "2", ...)
        user = {int(str(k).strip().lstrip("Tt")) - 1: v for k, v in self.cfg["materials"].items()}
        self.tool_mat = {}
        for t in sorted(self.vm.frac):
            name = user.get(t) or self.vm.tool_material.get(t)
            if not name:
                raise ValueError(f"Extruder {t+1}: material unknown. Add to config:\n  [materials]\n"
                                 f"  {t+1} = \"TPU_95A\"   # or PLA, PETG, TPU_85A, any TPU_<shore>A")
            if t not in user and self.vm.kind == "gcode":
                fn = self.vm.print_summary.get("tool_filament", {}).get(t, ("", ""))
                self.warnings.append(f"Extruder {t+1} filament '{fn[0] or fn[1]}' mapped to library "
                                     f"material '{name}' (override in [materials] if wrong / calibrated).")
            self.tool_mat[t] = self.process.apply(overrides.get(name) or get_material(name))

    # ------------------------------------------------------------------ axis
    def _orient(self):
        pc = self.cfg["part"]
        e = self.vm.extents()
        lens = {a: e[a][1] - e[a][0] for a in "xyz"}
        ax = pc["axis"].lower()
        if ax == "auto":
            ax = max(lens, key=lens.get)
        self.axis = ax
        self.info["extents_mm"] = {k: round(v, 2) for k, v in lens.items()}
        self.info["axis"] = ax

    # ------------------------------------------------------------------ slicing
    def _slices(self):
        vm = self.vm
        ax = self.axis
        pc = self.cfg["part"]
        tools = sorted(vm.frac)
        if ax == "z":
            perm = (0, 1, 2)
            U = vm.x0 + (np.arange(vm.shape[1]) + 0.5) * vm.dx
            V = vm.y0 + (np.arange(vm.shape[2]) + 0.5) * vm.dx
            du = np.full(len(U), vm.dx)
            thick = vm.layer_h.copy()
            self.u_is_build_z = False
            self.uv_names = ("X", "Y")
        elif ax == "x":
            perm = (1, 0, 2)
            U = 0.5 * (vm.z_bot + vm.z_top)
            V = vm.y0 + (np.arange(vm.shape[2]) + 0.5) * vm.dx
            du = vm.layer_h.copy()
            thick = np.full(vm.shape[1], vm.dx)
            self.u_is_build_z = True
            self.uv_names = ("Z", "Y")
        else:  # y
            perm = (2, 0, 1)
            U = 0.5 * (vm.z_bot + vm.z_top)
            V = vm.x0 + (np.arange(vm.shape[1]) + 0.5) * vm.dx
            du = vm.layer_h.copy()
            thick = np.full(vm.shape[2], vm.dx)
            self.u_is_build_z = True
            self.uv_names = ("Z", "X")
        dv = vm.dx
        F = {t: np.transpose(vm.fill(t), perm) for t in tools}
        eta = self._infill_eta()
        if eta < 0.999 and vm.infill is not None and vm.infill.any():
            scale = np.where(np.transpose(vm.infill, perm), np.float32(eta), np.float32(1.0))
            F = {t: f * scale for t, f in F.items()}
        D = np.transpose(vm.design, perm)
        H = np.transpose(vm.holes, perm)
        # keep only slices that contain the part
        has = D.any(axis=(1, 2))
        i0, i1 = np.argmax(has), len(has) - np.argmax(has[::-1])
        sl = slice(i0, i1)
        F = {t: f[sl] for t, f in F.items()}
        D, H, thick = D[sl], H[sl], thick[sl]
        if pc["base"].lower() == "max":
            F = {t: f[::-1] for t, f in F.items()}
            D, H, thick = D[::-1], H[::-1], thick[::-1]
        # merge thin slices
        native = float(np.median(thick))
        m = max(1, int(round(float(pc["slice_thickness"]) / native)))
        n = len(thick) // m
        if n < 4:
            m = 1; n = len(thick)
        def merge(a, op="mean"):
            a = a[: n * m].reshape((n, m) + a.shape[1:])
            return a.mean(axis=1)
        F = {t: merge(f) for t, f in F.items()}
        D = merge(D.astype(np.float32)) > 0.5
        # design voids must be enclosed in the *robot cross-section* plane (a lumen of a flat print or
        # an air inlet is open to the outside within a print layer, but enclosed in the cross-section)
        from .geometry.voxel import _enclosed_holes
        min_px = max(2, int(0.1 / (vm.dx * float(np.median(du)))))
        H = np.stack([_enclosed_holes(D[k], min_px) for k in range(D.shape[0])])
        thick = thick[: n * m].reshape(n, m).sum(axis=1)
        # clamp
        s_edges = np.r_[0, np.cumsum(thick)]
        clamp = float(pc.get("clamp_length", 0.0))
        k0 = int(np.searchsorted(s_edges, clamp - 1e-9))
        k0 = min(k0, n - 4)
        if k0 > 0:
            F = {t: f[k0:] for t, f in F.items()}
            D, H, thick = D[k0:], H[k0:], thick[k0:]
        self.F, self.D, self.H, self.thick = F, D, H, thick
        self.U, self.V, self.du, self.dv = U, V, du, dv
        self.UU, self.VV = np.meshgrid(U, V, indexing="ij")
        self.cell = np.outer(du, np.full(len(V), dv))
        self.s_edges = np.r_[0, np.cumsum(thick)]
        self.length = float(self.s_edges[-1])
        self.info["length_mm"] = round(self.length, 2)
        self.info["n_slices"] = len(thick)
        self.info["slice_thickness_mm"] = round(float(np.median(thick)), 3)

    def _infill_eta(self):
        """Axial stiffness efficiency of the sparse infill pattern (see infill.py)."""
        from .infill import efficiency, canonical
        vm = self.vm
        if vm.infill is None or not vm.infill.any():
            return 1.0
        ps = vm.print_summary or {}
        pat = ps.get("infill_pattern")
        if isinstance(pat, (list, tuple)):
            pat = pat[0] if pat else None
        rho = float(ps.get("infill_density_pct") or 15.0) / 100.0
        try:
            direction = float(str((vm.settings or {}).get("infill_direction", 45)).split(",")[0])
        except ValueError:
            direction = 45.0
        eta = efficiency(pat, rho, along_build_z=(self.axis == "z"),
                         axis_angle_deg=0.0 if self.axis == "x" else 90.0, infill_dir_deg=direction)
        self.info["infill"] = {"pattern": canonical(pat), "density_pct": round(100 * rho, 1), "eta": round(eta, 3)}
        return eta

    # ------------------------------------------------------------------ voids
    def _voids(self):
        H = self.H
        lab, n = ndimage.label(H)
        ns = H.shape[0]
        self.voids = []
        tc = self.cfg["tendons"]
        cell = self.cell
        # each void is measured inside its bounding box (the same sums as over the whole part, without
        # touching every voxel once per void: sliced prints have hundreds of small infill voids)
        for i, box in enumerate(ndimage.find_objects(lab), start=1):
            if box is None:
                continue
            mb = lab[box] == i
            cb = cell[box[1:]][None]
            per = mb.sum(axis=(1, 2))
            kl = np.nonzero(per)[0]
            ks = kl + box[0].start
            areas = (mb * cb).sum(axis=(1, 2))[kl]
            span = len(ks) / ns
            ma = float(areas.mean())
            if ma < 0.05:
                continue
            w = (mb * cb).sum()
            cu = float((mb * self.UU[box[1:]][None] * cb).sum() / w)
            cv = float((mb * self.VV[box[1:]][None] * cb).sum() / w)
            m = np.zeros(H.shape, bool)
            m[box] = mb
            self.voids.append(Void("other", (int(ks[0]), int(ks[-1])), span, ma, np.array([cu, cv]), m))
        # merge collinear segments of one lumen (a lumen interrupted by notch / disk gaps)
        if self.type == "tdcr":
            merged = []
            for v in sorted(self.voids, key=lambda v: -v.mask.sum()):
                for g in merged:
                    r_eq = math.sqrt(max(g.mean_area, v.mean_area) / math.pi)
                    if (np.linalg.norm(g.centroid_uv - v.centroid_uv) < max(0.5, r_eq)
                            and 0.33 < v.mean_area / g.mean_area < 3.0):
                        g.mask = g.mask | v.mask
                        g.slices = (min(g.slices[0], v.slices[0]), max(g.slices[1], v.slices[1]))
                        break
                else:
                    merged.append(v)
            for g in merged:
                per = g.mask.any(axis=(1, 2))
                g.span_frac = float((g.slices[1] - g.slices[0] + 1) / ns)
                g.mean_area = float((g.mask * cell[None]).sum() / max(per.sum(), 1) )
            self.voids = merged
        # design centroid
        w = self.D * self.cell[None]
        self.c_uv = np.array([(w * self.UU[None]).sum() / w.sum(), (w * self.VV[None]).sum() / w.sum()])
        for v in self.voids:
            off = np.linalg.norm(v.centroid_uv - self.c_uv)
            if self.type == "pneumatic":
                v.kind = "cavity" if v.mean_area >= 0.5 else "other"
            else:
                if v.span_frac >= 0.5 and v.mean_area <= float(tc["lumen_max_area"]):
                    v.kind = "lumen" if off > 0.4 else "bore"
                elif v.span_frac >= 0.5:
                    v.kind = "bore"
        self.lumens = [v for v in self.voids if v.kind == "lumen"]
        self.cavities = [v for v in self.voids if v.kind == "cavity"]
        self.info["voids"] = [f"{v.kind}: area {v.mean_area:.2f} mm^2, spans {100*v.span_frac:.0f}% of length, "
                              f"centre ({v.centroid_uv[0]:.2f}, {v.centroid_uv[1]:.2f})" for v in self.voids]
        if self.type == "tdcr" and not self.lumens:
            self.warnings.append("No tendon lumen detected (a thin hole running most of the length). "
                                 "Set [tendons] offset = <mm> and bend_direction to define the tendon.")
        if self.type == "pneumatic" and not self.cavities:
            raise ValueError("No enclosed air chamber detected. Check the file (is the chamber sealed in the "
                             "slices?) or set [part] type = \"tdcr\".")

    # ------------------------------------------------------------------ frame
    def _dir_from_str(self, s):
        s = str(s).strip().lower()
        sign = -1.0 if s.startswith("-") else 1.0
        a = s.lstrip("+-")
        names = [n.lower() for n in self.uv_names]
        if a in names:
            v = np.zeros(2); v[names.index(a)] = sign
            return v
        try:
            ang = math.radians(float(s))
            return np.array([math.cos(ang), math.sin(ang)])
        except ValueError:
            raise ValueError(f"bend_direction '{s}' must be auto, +/-{self.uv_names[0].lower()}, "
                             f"+/-{self.uv_names[1].lower()} or an angle in degrees in the slice plane")

    def _frame(self):
        tc = self.cfg["tendons"]
        bd = (tc if self.type == "tdcr" else self.cfg["pneumatic"]).get("bend_direction", "auto")
        self.active = None
        self.antagonist = None
        if self.type == "tdcr" and self.lumens:
            lum = sorted(self.lumens, key=lambda v: -np.linalg.norm(v.centroid_uv - self.c_uv))
            if str(tc.get("active", "auto")) != "auto":
                self.active = self.lumens[int(tc["active"])]
            elif str(bd) != "auto":
                want = self._dir_from_str(bd)
                self.active = max(self.lumens, key=lambda v: np.dot(v.centroid_uv - self.c_uv, want))
            else:
                self.active = lum[0]
        if str(bd) != "auto":
            b = self._dir_from_str(bd)
        elif self.active is not None:
            b = self.active.centroid_uv - self.c_uv
        elif self.type == "pneumatic":
            cav = max(self.cavities, key=lambda v: v.mean_area * v.span_frac)
            b = cav.centroid_uv - self.c_uv
            if np.linalg.norm(b) < 0.2:
                raise ValueError("Chamber is centred in the section: the actuator would extend, not bend. "
                                 "Set [pneumatic] bend_direction if it bends through other asymmetry.")
        else:
            b = np.array([1.0, 0.0])
            self.warnings.append("Bending direction unknown: assumed +" + self.uv_names[0])
        self.b = b / np.linalg.norm(b)
        if self.active is not None:
            for v in self.lumens:
                if v is self.active:
                    continue
                d = v.centroid_uv - self.c_uv
                if np.dot(d, self.b) < -0.7 * np.linalg.norm(d):
                    self.antagonist = v
        du_, dv_ = self.UU - self.c_uv[0], self.VV - self.c_uv[1]
        self.Ysec = du_ * self.b[0] + dv_ * self.b[1]
        self.Zsec = -du_ * self.b[1] + dv_ * self.b[0]

    # ------------------------------------------------------------------ sections
    def _soft_material(self):
        mats = list(self.tool_mat.values())
        soft = [m for m in mats if m.is_hyperelastic] or mats
        return min(soft, key=lambda m: m.initial_modulus())

    def _build_sections(self):
        ns = len(self.thick)
        pc = self.cfg["part"]
        soft = self._soft_material()
        self.soft = soft
        win = max(1, int(round(float(pc["contact_window"]) / float(np.median(self.thick)))))
        cav_mask = np.zeros_like(self.D)
        for v in self.cavities:
            cav_mask |= v.mask
        hole_all = self.H
        # envelope for contact (gaps that can close)
        Dm = self.D.astype(np.uint8)
        env = ndimage.maximum_filter1d(Dm, size=2 * win + 1, axis=0).astype(bool)
        contact = env & ~self.D & ~hole_all
        k_c = 0.3 * soft.initial_modulus()
        line_w = float(self.vm.print_summary.get("line_width") or 0.4) if self.vm.print_summary else 0.4
        self.line_w = line_w
        # profiles for notch detection
        Y = self.Ysec
        half_px = 0.5 * max(float(np.max(self.du)), self.dv)
        top = np.array([Y[d].max() + half_px if d.any() else np.nan for d in self.D])
        bot = np.array([Y[d].min() - half_px if d.any() else np.nan for d in self.D])
        top_ref = ndimage.maximum_filter1d(np.nan_to_num(top, nan=-1e9), size=2 * win + 1)
        bot_ref = -ndimage.maximum_filter1d(np.nan_to_num(-bot, nan=-1e9), size=2 * win + 1)
        kt_pos = self._notch_kt(top_ref - top, top - bot, half_px)
        kt_neg = self._notch_kt(bot - bot_ref, top - bot, half_px)
        self.profile = dict(top=top, bot=bot, top_ref=top_ref, bot_ref=bot_ref, kt_pos=kt_pos, kt_neg=kt_neg)
        e_close, gap_meta = self._gap_closure(contact, top_ref - top > 2.5 * half_px,
                                              bot - bot_ref > 2.5 * half_px)
        # tendon offsets per slice
        ty_act = self._lumen_offsets(self.active)
        ty_ant = self._lumen_offsets(self.antagonist)
        # composition per slice (for interfaces)
        tools = sorted(self.F)
        dom = np.stack([self.F[t] for t in tools])            # (nt, ns, nu, nv)
        self.elements = []
        sec_cache = {}
        self.slice_kind = []
        max_cav = float((cav_mask * self.cell[None]).sum(axis=(1, 2)).max()) if cav_mask.any() else 0.0
        for k in range(ns):
            prog.step(k, ns, f"Cross-section {k + 1} of {ns}")
            maps = [(self.tool_mat[t], self.F[t][k]) for t in tools]
            cm = contact[k]
            sec = Section.from_maps(f"slice{k}", self.Ysec, self.Zsec, self.cell, maps,
                                    cavity_mask=cav_mask[k], contact_mask=cm if cm.any() else None,
                                    contact_k=k_c, bin_h=min(float(np.min(self.du)), self.dv),
                                    contact_close=float(e_close[k]))
            sig = sec.signature()
            if sig in sec_cache:
                sec = sec_cache[sig]
            else:
                sec_cache[sig] = sec
            meta = {"Kt_pos": float(kt_pos[k]), "Kt_neg": float(kt_neg[k])}
            if gap_meta[k] is not None:
                meta["gap"] = gap_meta[k]
            if self.active is not None:
                meta["tendon_y"] = [ty_act[k]] + ([ty_ant[k]] if self.antagonist is not None else [])
            # stacked multi-material interface with neighbouring slices
            inter = self._interface(k, dom, tools)
            if inter:
                meta["interface"] = inter
            kind = "body"
            cav_area_k = float((cav_mask[k] * self.cell).sum())
            if cav_area_k > 0.3 * max_cav:
                kind = "chamber"
            elif cav_area_k > 0 and kt_pos[k] <= 1.01 and kt_neg[k] <= 1.01:
                kind = "air channel"
            elif kt_pos[k] > 1.01 or kt_neg[k] > 1.01:
                kind = "notch/shoulder"
            stiff_here = [self.tool_mat[t] for t in tools
                          if (not self.tool_mat[t].is_hyperelastic) and (self.F[t][k] * self.cell).sum() > 0.5]
            if stiff_here and kind == "body":
                kind = f"{stiff_here[0].name} region"
            self.slice_kind.append(kind)
            s0, s1 = self.s_edges[k], self.s_edges[k + 1]
            self.elements.append(Element(float(s0), float(s1), sec, f"{kind} @s={0.5*(s0+s1):.1f}", meta))
        self.info["unique_sections"] = len(sec_cache)
        self.info["max_notch_Kt"] = round(float(max(kt_pos.max(), kt_neg.max())), 2)

    def _gap_closure(self, contact, rec_pos, rec_neg):
        """Closure strain per slice for every gap (run of slices whose outline is recessed).

        Under a bending moment that is nearly constant across a gap, curvature follows the
        local compliance 1/EI. A gap closes when the shortening of its outer edge, integrated
        over the gap, equals the gap length, so slice k closes at
        e_close = -L * (1/EI_k) / sum(ds/EI)   (= -1 when the stiffness is uniform).
        rec_pos / rec_neg: slices recessed on the +y / -y side (notch or disk gap)."""
        ns = len(self.thick)
        has = contact.reshape(ns, -1).any(axis=1)
        rec_pos = np.asarray(rec_pos, bool) & has
        rec_neg = np.asarray(rec_neg, bool) & has
        e_sum = np.zeros(ns); e_n = np.zeros(ns)
        meta = [None] * ns
        self.gaps = []
        if not (rec_pos.any() or rec_neg.any()):
            return np.full(ns, -1.0), meta
        Y = self.Ysec
        cell = np.broadcast_to(np.asarray(self.cell, float), Y.shape)
        EI = np.zeros(ns)
        for k in np.nonzero(rec_pos | rec_neg)[0]:
            W = sum(self.tool_mat[t].initial_modulus() * self.F[t][k] for t in self.F) * cell
            EA = W.sum()
            if EA <= 0:
                continue
            yc = (W * Y).sum() / EA
            EI[k] = (W * (Y - yc) ** 2).sum()
        rid = 0
        for side, rec in ((+1, rec_pos), (-1, rec_neg)):
            lab, n = ndimage.label(rec)
            for r in range(1, n + 1):
                ks = np.nonzero(lab == r)[0]
                if not (EI[ks] > 0).all():
                    continue
                ds = self.thick[ks]
                L = float(ds.sum())
                w = 1.0 / EI[ks]
                ec = -L * w / float((w * ds).sum())
                e_sum[ks] += ec; e_n[ks] += 1
                ys = np.concatenate([Y[contact[k]] for k in ks])
                y_edge = float(ys.max()) if side > 0 else float(ys.min())
                rid += 1
                g = (rid, L, y_edge)
                for k in ks:
                    meta[k] = (meta[k] or []) + [g]
                self.gaps.append(dict(side=side, s0=float(self.s_edges[ks[0]]), s1=float(self.s_edges[ks[-1] + 1]),
                                      length=L, y_edge=y_edge, e_close_min=float(ec.min()),
                                      e_close_max=float(ec.max())))
        e_close = np.where(e_n > 0, e_sum / np.maximum(e_n, 1), -1.0)
        e_close[np.abs(e_close + 1.0) < 1e-6] = -1.0
        return e_close, meta

    def _notch_kt(self, depth, height, half_px):
        """Kt for runs of slices whose surface is recessed (notches, gaps next to disks)."""
        ns = len(depth)
        kt = np.ones(ns)
        depth = np.nan_to_num(depth)
        tol = 2.5 * half_px
        is_n = depth > tol
        lab, n = ndimage.label(is_n)
        t_sl = float(np.median(self.thick))
        rmin = max(0.5 * self.line_w, 0.5 * t_sl, 0.1)
        if not hasattr(self, "notch_info"):
            self.notch_info = []
        s_mid = 0.5 * (self.s_edges[1:] + self.s_edges[:-1])
        for i in range(1, n + 1):
            idx = np.nonzero(lab == i)[0]
            d = depth[idx]
            sc = s_mid[idx]
            dmax = float(d.max())
            band = max(3 * half_px, 0.15 * dmax)
            bot = d >= dmax - band
            flat = d >= dmax - 1.5 * half_px
            rho = None
            if flat.sum() >= 3 and (sc[flat].max() - sc[flat].min()) >= 0.4 * (sc.max() - sc.min() + t_sl):
                # flat-bottomed notch / gap next to a disk: corners govern
                trans = max((d < 0.9 * dmax).sum() / 2.0 * t_sl, 0.0) + 0.5 * t_sl
                rho = min(trans, dmax)
            elif bot.sum() >= 3:
                A = np.c_[sc[bot] ** 2, sc[bot], np.ones(bot.sum())]
                coef, *_ = np.linalg.lstsq(A, d[bot], rcond=None)
                if coef[0] < -1e-9:
                    rho = 1.0 / (2 * abs(coef[0]))
            if rho is None:
                rho = 0.5 * (len(idx) * t_sl)
            rho = max(rho, rmin)
            lig_half = float(np.nanmin(height[idx])) / 2
            k = kt_notch_bending(dmax, rho, lig_half)
            root = idx[d >= 0.5 * dmax]
            kt[root] = k
            self.notch_info.append((float(sc.mean()), dmax, rho, k))
        return kt

    def _lumen_offsets(self, void):
        ns = len(self.thick)
        if void is None:
            return np.zeros(ns)
        m = void.mask
        out = np.full(ns, np.nan)
        for k in range(ns):
            if m[k].any():
                w = self.cell[m[k]]
                out[k] = float((self.Ysec[m[k]] * w).sum() / w.sum())
        good = ~np.isnan(out)
        out = np.interp(np.arange(ns), np.nonzero(good)[0], out[good])
        return out

    def _interface(self, k, dom, tools):
        ns = dom.shape[1]
        soft_t = [t for t in tools if self.tool_mat[t] is self.soft]
        if not soft_t or len(tools) < 2:
            return None
        si = tools.index(soft_t[0])
        here = dom[si, k] > 0.5
        if here.sum() < 4:
            return None
        for kk in (k - 1, k + 1):
            if 0 <= kk < ns:
                for j, t in enumerate(tools):
                    if j == si or self.tool_mat[t].name == self.soft.name:
                        continue
                    other = dom[j, kk] > 0.5
                    if (here & other).sum() >= 0.1 * here.sum():
                        info = get_interface(self.soft, self.tool_mat[t])
                        return {"soft": self.soft, "Kt": float(info.get("Kt", 1.5)),
                                "bond_strength": float(info["bond_strength"]), "key": info["key"]}
        return None

    # ------------------------------------------------------------------ print context
    def _ctx(self):
        pc = self.cfg["part"]
        po = str(pc.get("print_orientation", "auto"))
        if po != "auto":
            n = layer_normal_for(po)
            src = "config"
        elif not self.vm.build_z_known and self.vm.kind == "mesh":
            n = (1.0, 0.0, 0.0) if self.axis == "z" else (0.0, self.b[0], -self.b[1])
            src = "assumed: file Z = build direction"
        elif self.axis == "z":
            n = (1.0, 0.0, 0.0); src = "sliced file"
        else:
            n = (0.0, self.b[0], -self.b[1]); src = "sliced file"
        lh = float(np.median(self.vm.layer_h))
        self.ctx = PrintContext(layer_normal=n, layer_height=lh,
                                orientation_name=self._orient_name(n) + f" ({src})")

    @staticmethod
    def _orient_name(n):
        n = np.abs(n)
        if n[0] > 0.7:
            return "layers perpendicular to robot axis (printed upright)"
        if n[1] > 0.7:
            return "layers stacked along the bending direction (printed flat)"
        if n[2] > 0.7:
            return "layers parallel to the bending plane (printed on its side)"
        return f"oblique layers n={tuple(round(float(a), 2) for a in n)}"

    # ------------------------------------------------------------------ description
    def describe(self):
        vm = self.vm
        lines = [vm.summary(),
                 f"robot type: {self.type}; axis = build {self.axis.upper()} "
                 f"(extents {self.info['extents_mm']}), length after clamp {self.length:.1f} mm, "
                 f"{self.info['n_slices']} slices of {self.info['slice_thickness_mm']} mm "
                 f"({self.info['unique_sections']} unique sections)",
                 f"materials: " + ", ".join(f"T{t+1}={m.name}" for t, m in self.tool_mat.items()),
                 f"print orientation: {self.ctx.orientation_name}; layer height {self.ctx.layer_height:.2f} mm",
                 f"bending direction (slice plane {self.uv_names}): ({self.b[0]:+.2f}, {self.b[1]:+.2f})",
                 "voids found:"] + ["  " + s for s in self.info["voids"]]
        if self.active is not None:
            ty = self.elements[0].meta["tendon_y"][0]
            lines.append(f"active tendon lumen offset {ty:.2f} mm"
                         + (", antagonist lumen found" if self.antagonist is not None else ""))
        lines.append(f"max geometric Kt detected (notch roots / shoulders): {self.info['max_notch_Kt']}")
        fs = self.elements[0].section
        lines.append(f"base section: A={fs.area:.1f} mm^2 (filled), EI0={fs.EI0:.0f} N mm^2; "
                     f"mass {self.rod._el_tail[0]*1000:.1f} g")
        ps = vm.print_summary
        if ps:
            keys = ["layer_height", "line_width", "wall_loops", "infill_density_pct", "infill_pattern",
                    "outer_wall_speed", "nozzle_temp", "flow_ratio", "filament_name"]
            lines.append("slicer settings: " + "; ".join(f"{k}={ps.get(k)}" for k in keys if ps.get(k)))
        if "infill" in self.info:
            i = self.info["infill"]
            lines.append(f"sparse infill: {i['pattern']} {i['density_pct']:g}% -> axial stiffness efficiency "
                         f"{i['eta']:.2f} along the robot axis")
        return "\n".join(lines)
