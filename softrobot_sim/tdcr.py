"""
Tendon-driven continuum robot (TDCR) builder.

Layouts
  uniform  : prismatic backbone (rod, tube, rectangular bar) with tendon lumens
  notched  : backbone with periodic notches / cut-outs (flexure joints)
  disks    : soft backbone with spacer disks (same TPU, stiffer TPU, PLA or PETG),
             co-printed "stacked" (planar bond) or as a "sleeve" around the backbone

Bending is planar in the x-y plane; the active tendon sits at +y.
"""
from __future__ import annotations

import math
import numpy as np

from .materials import get_material, get_interface
from .section import Section, rect, circle, above, below
from .rod import Rod, Element, LoadCase, Tendon
from .failure import (PrintContext, layer_normal_for, kt_notch_bending, kt_shoulder_bending)
from .analysis import run_sweep, find_limits, interp_load_for_angle


def _backbone_shape(bb):
    shape = bb.get("shape", "rect").lower()
    if shape == "rect":
        H, W = bb["height"], bb["width"]
        return (lambda Y, Z: rect(-H / 2, H / 2, -W / 2, W / 2)(Y, Z)), H, W, None
    if shape == "circle":
        D = bb["diameter"]
        return circle(0, 0, D / 2), D, D, None
    if shape == "tube":
        D, d = bb["diameter"], bb["inner_diameter"]
        out, inn = circle(0, 0, D / 2), circle(0, 0, d / 2)
        return (lambda Y, Z: out(Y, Z) & ~inn(Y, Z)), D, D, inn
    if shape == "rect_tube":
        H, W, t = bb["height"], bb["width"], bb["wall"]
        o = rect(-H / 2, H / 2, -W / 2, W / 2)
        i = rect(-H / 2 + t, H / 2 - t, -W / 2 + t, W / 2 - t)
        return (lambda Y, Z: o(Y, Z) & ~i(Y, Z)), H, W, i
    raise ValueError(f"unknown backbone shape '{shape}' (rect | circle | tube | rect_tube)")


class TDCRModel:
    def __init__(self, design: dict, material_overrides: dict | None = None, ds_max=None):
        self.d = design
        self.warnings = []
        mo = material_overrides or {}
        g = design["geometry"]
        bb = design["backbone"]
        td = design["tendons"]
        pr = design.get("print", {})
        self.L = float(g["length"])
        self.layout = g.get("layout", "uniform").lower()
        from . import registry
        self.process = registry.process(design.get("process"))
        self.mat = self.process.apply(mo.get(bb["material"]) or get_material(bb["material"]))
        self.shape, self.H, self.W, self.inner = _backbone_shape(bb)
        self.r_t = float(td["offset"])
        self.hole_d = float(td.get("hole_diameter", 1.2))
        self.antagonist = bool(td.get("antagonist", True))
        self.mu = float(td.get("friction_mu", 0.0))
        self.ctx = PrintContext(layer_normal=layer_normal_for(pr.get("orientation", "vertical")),
                                layer_height=float(pr.get("layer_height", 0.2)),
                                orientation_name=pr.get("orientation", "vertical"))
        self.line_w = float(pr.get("line_width", 0.4))
        self.disk_mat = None
        if self.layout == "disks":
            dk = design["disks"]
            self.disk_mat = self.process.apply(mo.get(dk["material"]) or get_material(dk["material"]))
        self._sections = {}
        self.rod = self._build(ds_max)
        self._check_printability()

    # -------------------------------------------------------------- sections
    def _bbox(self, extra=0.0):
        R = 0.5 * max(self.H, self.W) + extra
        return (-R - 0.05, R + 0.05), (-R - 0.05, R + 0.05)

    def _holes(self, sec):
        sec.cut(circle(self.r_t, 0, self.hole_d / 2))
        if self.antagonist:
            sec.cut(circle(-self.r_t, 0, self.hole_d / 2))

    def full_section(self):
        if "full" not in self._sections:
            yr, zr = self._bbox(self._disk_extra())
            s = Section("full", yr, zr).add(self.shape, self.mat)
            self._holes(s)
            self._sections["full"] = s.finalize()
        return self._sections["full"]

    def _disk_extra(self):
        if self.layout == "disks":
            return max(0.0, 0.5 * self.d["disks"]["diameter"] - 0.5 * max(self.H, self.W))
        return 0.0

    def notch_section(self, side):
        key = f"notch{side}"
        if key not in self._sections:
            nt = self.d["notches"]
            dpt = float(nt["depth"])
            yr, zr = self._bbox()
            s = Section(key, yr, zr).add(self.shape, self.mat)
            region = None
            top, bot = self.H / 2, -self.H / 2
            if side in ("+", "both"):
                region = above(top - dpt)
            if side in ("-", "both"):
                r2 = below(bot + dpt)
                region = r2 if region is None else (lambda Y, Z, a=region, b=r2: a(Y, Z) | b(Y, Z))
            s.cut(region)
            self._holes(s)
            # gap closes when the notch faces touch: contact fibers in removed region
            pitch = float(nt["pitch"]); w = float(nt["width"])
            k_c = self.mat.initial_modulus() * w / pitch
            outline = self.shape
            s.contact(lambda Y, Z: region(Y, Z) & outline(Y, Z), k_c)
            self._sections[key] = s.finalize()
        return self._sections[key]

    def disk_section(self):
        if "disk" not in self._sections:
            dk = self.d["disks"]
            D = float(dk["diameter"])
            yr, zr = self._bbox(self._disk_extra())
            s = Section("disk", yr, zr)
            s.add(circle(0, 0, D / 2), self.disk_mat)
            s.add(self.shape, self.mat)
            if self.inner is not None and dk.get("join", "stacked") == "stacked":
                s.add(self.inner, self.disk_mat)   # stacked disk is a full slab
            self._holes(s)
            self._sections["disk"] = s.finalize()
        return self._sections["disk"]

    def gap_section(self):
        if "gap" not in self._sections:
            dk = self.d["disks"]
            D = float(dk["diameter"])
            yr, zr = self._bbox(self._disk_extra())
            s = Section("gap", yr, zr).add(self.shape, self.mat)
            self._holes(s)
            gap = float(dk["pitch"]) - float(dk["thickness"])
            k_c = self.disk_mat.initial_modulus() * gap / float(dk["pitch"])
            shp = self.shape
            s.contact(lambda Y, Z: circle(0, 0, D / 2)(Y, Z) & ~shp(Y, Z), k_c)
            self._sections["gap"] = s.finalize()
        return self._sections["gap"]

    # ------------------------------------------------------------------ rod
    def _build(self, ds_max):
        L = self.L
        els = []
        guide_cont = {"type": "continuous", "d": self.hole_d, "material": self.mat}
        if self.layout == "uniform":
            els.append(Element(0, L, self.full_section(), "body", {"guide": guide_cont}))
            ds = ds_max or L / 200
        elif self.layout == "notched":
            nt = self.d["notches"]
            p, w, dpt = float(nt["pitch"]), float(nt["width"]), float(nt["depth"])
            rr = float(nt.get("root_radius", w / 2))
            side_mode = nt.get("side", "both").lower()
            start = float(nt.get("start", p))
            end_m = float(nt.get("end_margin", p / 2))
            centers = np.arange(start, L - end_m + 1e-9, p)
            if len(centers) == 0:
                raise ValueError("no notches fit: check notches.pitch/start/end_margin vs geometry.length")
            lumen_edge = self.H / 2 - (self.r_t + self.hole_d / 2)
            if dpt > lumen_edge and side_mode in ("both", "tendon", "alternating"):
                # tendon crosses the notch gaps and is guided by the segments' holes (like disks)
                guide_cont = {"type": "disk", "d": self.hole_d, "t": p - w, "pitch": w, "material": self.mat}
            s = 0.0
            for j, c in enumerate(centers):
                a, b = c - w / 2, c + w / 2
                if a > s:
                    els.append(Element(s, a, self.full_section(), "segment", {"guide": guide_cont}))
                side = {"both": "both", "tendon": "+", "opposite": "-",
                        "alternating": "+" if j % 2 == 0 else "-"}[side_mode]
                lig = self.H - dpt * (2 if side == "both" else 1)
                if lig <= 0:
                    raise ValueError("notch depth leaves no ligament")
                kt = kt_notch_bending(dpt, rr, lig / 2)
                meta = {"guide": guide_cont, "notch": j,
                        "Kt_pos": kt if side in ("+", "both") else 1.0,
                        "Kt_neg": kt if side in ("-", "both") else 1.0}
                els.append(Element(a, b, self.notch_section(side), f"notch#{j+1}", meta))
                s = b
            if s < L:
                els.append(Element(s, L, self.full_section(), "segment", {"guide": guide_cont}))
            self.kt_notch = kt
            ds = ds_max or min(w / 2, 0.5)
        elif self.layout == "disks":
            dk = self.d["disks"]
            p, t = float(dk["pitch"]), float(dk["thickness"])
            D = float(dk["diameter"])
            fillet = float(dk.get("fillet_radius", 0.3))
            step = max(0.0, (D - self.H) / 2)
            kt = kt_shoulder_bending(step, fillet, self.H / 2)
            inter = None
            if self.disk_mat.name != self.mat.name:
                info = get_interface(self.mat, self.disk_mat)
                inter = {"soft": self.mat, "Kt": float(info.get("Kt", 1.5)),
                         "bond_strength": float(info["bond_strength"]), "key": info["key"]}
            gap = p - t
            guide = {"type": "disk", "d": self.hole_d, "t": t, "pitch": gap, "material": self.disk_mat}
            s = 0.0
            disk_starts = np.arange(p - t, L - t + 1e-9, p)
            for j, a in enumerate(disk_starts):
                if a > s:
                    meta = {"Kt_pos": kt, "Kt_neg": kt, "guide": guide}
                    if inter:
                        meta["interface"] = inter
                    els.append(Element(s, a, self.gap_section(), f"gap#{j+1}", meta))
                els.append(Element(a, a + t, self.disk_section(), f"disk#{j+1}", {}))
                s = a + t
            if s < L - 1e-9:
                els.append(Element(s, L, self.full_section(), "tip", {"guide": guide_cont}))
            self.kt_notch = kt
            ds = ds_max or min(gap / 3, 0.5)
        else:
            raise ValueError(f"unknown layout '{self.layout}' (uniform | notched | disks)")
        return Rod(els, base_angle_deg=float(self.d["geometry"].get("base_angle_deg", 90.0)), ds_max=ds)

    # ----------------------------------------------------------- printability
    def _check_printability(self):
        lw = self.line_w
        wall = self.H / 2 - (self.r_t + self.hole_d / 2)
        if self.layout == "disks":
            if self.r_t + self.hole_d / 2 > self.d["disks"]["diameter"] / 2 - lw:
                self.warnings.append("Tendon hole breaks out of the disk edge.")
        elif wall < 2 * lw - 1e-9:
            self.warnings.append(f"Wall between tendon lumen and surface is {wall:.2f} mm "
                                 f"(< 2 extrusion widths = {2*lw:.1f} mm): weak, likely to tear/leak.")
        if self.layout == "notched":
            nt = self.d["notches"]
            dpt = nt["depth"]
            lumen_edge = self.H / 2 - (self.r_t + self.hole_d / 2)
            if dpt > lumen_edge and nt.get("side", "both") in ("both", "tendon", "alternating"):
                self.warnings.append("Notches cut through the tendon lumen: the tendon crosses each notch gap "
                                     "and bears on the segment hole edges (modelled like spacer disks). "
                                     "Chamfer/round the hole exits to avoid sawing.")
            lig = self.H - dpt * (2 if nt.get("side", "both") == "both" else 1)
            if lig < 3 * lw:
                self.warnings.append(f"Notch ligament {lig:.2f} mm < 3 extrusion widths: "
                                     "very few perimeters, high variability.")
            if nt.get("root_radius", nt["width"] / 2) < lw / 2:
                self.warnings.append("Notch root radius smaller than half a nozzle width is not "
                                     "printable; the real radius will be ~nozzle radius.")
        if self.layout == "disks":
            t = self.d["disks"]["thickness"]
            if t < 4 * self.ctx.layer_height:
                self.warnings.append("Disk thinner than 4 layers: weak disks / poor bond.")
        if self.ctx.layer_normal[0] > 0.5 and self.layout in ("notched", "disks"):
            self.warnings.append("Printed vertically: bending stress pulls layers apart at notch roots / "
                                 "disk junctions. Interlayer strength governs - consider hotter, "
                                 "slower printing or printing flat if the geometry allows.")

    # ---------------------------------------------------------------- loads
    def load_case(self, F, tip_force=None):
        ld = self.d.get("loads", {})
        tf = tip_force if tip_force is not None else tuple(ld.get("tip_force", [0.0, 0.0]))
        grav = (0.0, -9.81) if ld.get("gravity", False) else None
        tendons = [Tendon(F, self.r_t, self.mu)]
        if self.antagonist and ld.get("antagonist_pretension", 0.0) > 0:
            tendons.append(Tendon(float(ld["antagonist_pretension"]), -self.r_t, self.mu))
        return LoadCase(tendons=tendons, tip_force=tf, gravity=grav)

    def anchor_check(self, F_tip):
        td = self.d["tendons"]
        t_a = float(td.get("tip_anchor_thickness", 2.0))
        dk = float(td.get("knot_diameter", 2.0 * self.hole_d))
        mat = self.disk_mat if self.layout == "disks" else self.mat
        tau = F_tip / (math.pi * dk * t_a)
        cap = 0.6 * (mat.strength_z if self.ctx.layer_normal[0] > 0.5 else mat.uts)
        return tau / cap, f"tendon knot/crimp ({dk:.1f} mm) punching through {t_a:.1f} mm of {mat.name}, tau={tau:.2f} MPa"

    def sweep(self, F_max=None, steps=None, verbose=False):
        ld = self.d.get("loads", {})
        F_max = float(F_max if F_max is not None else ld.get("max_tendon_force", 30.0))
        n = int(steps or ld.get("steps", 25))
        values = np.linspace(0.0, F_max, n + 1)

        def extra(F, sol):
            Ft = sol.tendon_force[-1] if len(sol.tendon_force) else F
            return {"anchor_pullout": self.anchor_check(Ft)}

        sw = run_sweep(self.rod, self.load_case, values, self.ctx, "tendon force", "N",
                       extra_checks=extra, verbose=verbose)
        find_limits(sw, F_max)
        sw.warnings = list(self.warnings)
        return sw

    def tip_stiffness(self, F, dF=0.05):
        """Lateral tip stiffness [N/mm] at tendon force F (finite difference)."""
        s0 = self.rod.solve(self.load_case(F))
        th = s0.theta[-1]
        nvec = np.array([-math.sin(th), math.cos(th)])
        s1 = self.rod.solve(self.load_case(F, tip_force=tuple(dF * nvec)))
        d = np.dot(s1.tip - s0.tip, nvec)
        return dF / d if d > 0 else float("nan")

    def describe(self):
        g = self.d["geometry"]; bb = self.d["backbone"]
        lines = [f"TDCR '{self.d.get('name', '')}' - layout {self.layout}, length {self.L:g} mm",
                 f"  backbone: {bb.get('shape','rect')} {self.H:g} x {self.W:g} mm, material {self.mat.name}",
                 f"  tendon offset {self.r_t:g} mm, lumen {self.hole_d:g} mm, friction mu={self.mu:g}",
                 f"  print orientation: {self.ctx.orientation_name}, layer {self.ctx.layer_height:g} mm"]
        if self.layout == "notched":
            nt = self.d["notches"]
            lines.append(f"  notches: pitch {nt['pitch']} width {nt['width']} depth {nt['depth']} "
                         f"side {nt.get('side','both')}, root r {nt.get('root_radius', nt['width']/2)} "
                         f"-> Kt = {self.kt_notch:.2f}")
        if self.layout == "disks":
            dk = self.d["disks"]
            lines.append(f"  disks: {self.disk_mat.name} D{dk['diameter']} x {dk['thickness']} every "
                         f"{dk['pitch']} mm ({dk.get('join','stacked')}), shoulder Kt = {self.kt_notch:.2f}")
        fs = self.full_section()
        lines.append(f"  section: A={fs.area:.1f} mm^2, EI0={fs.EI0:.0f} N mm^2, "
                     f"mass {self.rod._el_tail[0]*1000:.1f} g")
        return "\n".join(lines)
