"""
Multi-segment, multi-tendon TDCR in 3-D (rod3d.Rod3D), with antagonistic tendons, workspace and
payload maps.

Design file (type = "tdcr3d", or any TDCR design with [[segments]] or [[tendon]] tables): the same
[geometry] / [backbone] / [disks] / [tendons] / [print] tables as a planar TDCR design, plus either

    [[segments]]        # one per segment, with equally spaced tendons
    length = 80.0       # mm
    tendons = 3         # tendons ending at the end of this segment, equally spaced around the axis
    radius = 8.0        # mm from the axis
    phase_deg = 0.0     # angle of the first tendon (0 = +y, 90 = +z of the base section)
    max_force = 20.0    # N, largest actuation force of this segment

or individual tendons (see tendons.py; this is what the app's tendon editor writes):

    [[tendon]]
    angle_deg = 0.0     # 0 = +y, 90 = +z of the base section
    radius = 8.0
    anchor = 80.0       # mm from the base ("tip" or left out = the free end); or segment = k
    max_force = 20.0

With only [[tendon]] tables the robot length is [geometry] length. Tendons tied off at the same
place form a segment. Tendons of distal segments run through (and also load) the proximal ones.

Actuation of a segment = (bending direction psi, force F): the tendon forces are the smallest
non-negative set whose moment equals that of one tendon with force F at angle psi, plus each
tendon's pretension (antagonistic co-contraction, which stiffens the robot).

Multi3D holds everything that does not depend on where the sections come from; Part3DModel
(part3d.py) uses it for sliced files and meshes.
"""
from __future__ import annotations

import math
import time

import numpy as np

from .analysis import contact_state, self_contact
from .failure import MODE_LABEL
from .rod import probe_force
from .rod3d import Rod3D, LoadCase3D, Tendon3D, evaluate_3d, planar_equivalent, fibers2d
from .section import circle
from .tdcr import TDCRModel
from . import progress as prog
from . import tendons as tdn

G_MM = 9.81e-3          # N per gram


class _Sections(TDCRModel):
    """TDCRModel that cuts a hole for every tendon of every segment."""

    def __init__(self, design, holes, material_overrides=None):
        self._all_holes = holes
        super().__init__(design, material_overrides=material_overrides)

    def _holes(self, sec):
        for (y, z) in self._all_holes:
            sec.cut(circle(y, z, self.hole_d / 2))

    def _check_printability(self):
        super()._check_printability()
        if self.layout == "disks":
            D = float(self.d["disks"]["diameter"])
            for (y, z) in self._all_holes:
                if math.hypot(y, z) + self.hole_d / 2 > D / 2 - self.line_w:
                    self.warnings.append("A tendon hole breaks out of the disk edge.")
                    break


class Multi3D:
    """Shared actuation, sweeps, assessment and workspace of a multi-tendon 3-D robot.

    A subclass sets: rod (Rod3D), tendons (tendons.TendonDef with y, z [and path] in the rod's
    section frame), segments (tendons.segments), ctx, warnings, name, L, steps_default,
    anchor_material and dir_offset (deg: editor-frame angle of the rod's section y axis)."""
    is3d = True
    dir_offset = 0.0

    def _finish_tendons(self):
        """Per-element tendon positions for tendons that follow a hole."""
        if any(t.path is not None for t in self.tendons):
            for i, el in enumerate(self.rod.elements):
                el.meta["tendon_yz"] = [(float(t.path[i, 0]), float(t.path[i, 1])) if t.path is not None
                                        else (t.y, t.z) for t in self.tendons]
        self._seg_of = {}
        for sg in self.segments:
            for i in sg["tendon_ids"]:
                self._seg_of[i] = sg["index"]
            # moment directions of the tendons in the rod frame (nnls actuation)
            sg["rod_angles"] = [math.degrees(math.atan2(self.tendons[i].z, self.tendons[i].y))
                                for i in sg["tendon_ids"]]

    @property
    def tendon_info(self):
        """(segment index, angle deg, y, z, s_end) per tendon, rod frame."""
        return [(self._seg_of[i], math.degrees(math.atan2(t.z, t.y)) % 360.0, t.y, t.z, t.anchor)
                for i, t in enumerate(self.tendons)]

    @property
    def mu(self):
        return max((t.mu for t in self.tendons), default=0.0)

    @property
    def pretension(self):
        return max((t.pretension for t in self.tendons), default=0.0)

    # ---------------------------------------------------------------- actuation
    def tendon_forces(self, actuation):
        """actuation: list of (psi_deg, F) per segment (psi in the rod frame) -> force of every tendon."""
        from scipy.optimize import nnls
        F = np.array([t.pretension for t in self.tendons], float)
        for sg, act in zip(self.segments, actuation):
            if act is None:
                continue
            psi, Fm = act
            if Fm <= 0:
                continue
            ang = np.radians(sg["rod_angles"])
            A = np.vstack([np.cos(ang), np.sin(ang)])
            b = Fm * np.array([math.cos(math.radians(psi)), math.sin(math.radians(psi))])
            f, _ = nnls(A, b)
            F[sg["tendon_ids"]] += f
        return F

    def load_case(self, actuation, payload_g=0.0, gravity=False, tip_force=None):
        F = self.tendon_forces(actuation)
        tl = [Tendon3D(float(F[i]), t.y, t.z, t.mu, s_end=t.anchor, name=t.name)
              for i, t in enumerate(self.tendons)]
        tf = np.zeros(3)
        if payload_g:
            tf += np.array([0.0, -payload_g * G_MM, 0.0])        # robot points +Y: payload hangs along -Y
        if tip_force is not None:
            tf += np.asarray(tip_force, float)
        return LoadCase3D(tendons=tl, tip_force=tuple(tf), gravity=(0.0, -9.81, 0.0) if gravity else None)

    def solve(self, actuation, payload_g=0.0, gravity=False, m0_guess=None):
        return self.rod.solve(self.load_case(actuation, payload_g, gravity), m0_guess=m0_guess)

    def anchor_check(self, t, F):
        """Knot / crimp of tendon t punching through the material it bears on."""
        mat = self.anchor_material
        tau = F / (math.pi * t.knot * t.t_anchor)
        cap = 0.6 * (mat.strength_z if self.ctx.layer_normal[0] > 0.5 else mat.uts)
        return tau / cap, (f"tendon knot/crimp ({t.knot:.1f} mm) punching through {t.t_anchor:.1f} mm of "
                           f"{mat.name}, tau={tau:.2f} MPa")

    def assess(self, sol, lc=None):
        a = evaluate_3d(self.rod, sol, self.ctx)
        # tendon anchors at each segment end
        for sg in self.segments:
            ids = sg["tendon_ids"]
            if sol.tendon_force.size == 0:
                continue
            k = np.searchsorted(sol.s_mid, sg["s_end"]) - 1
            k = int(np.clip(k, 0, len(sol.s_mid) - 1))
            best = None
            for i in ids:
                Fi = float(sol.tendon_force[k, i])
                if Fi > 0:
                    u, d = self.anchor_check(self.tendons[i], Fi)
                    if best is None or u > best[0]:
                        best = (u, d)
            if best is not None:
                key = "anchor_pullout" if len(self.segments) == 1 else f"anchor_pullout_seg{sg['index'] + 1}"
                a.extra[key] = (best[0], f"segment {sg['index'] + 1}: {best[1]}")
        vrod, vsol = planar_equivalent(self.rod, sol)
        closed, where = contact_state(vrod, vsol)
        return a, closed, where

    # ---------------------------------------------------------------- sweeps
    def sweep(self, segment=None, direction_deg=0.0, F_max=None, steps=20, payload_g=0.0, gravity=False,
              progress=None):
        """Ramp the actuation of one segment (default: all segments together, same direction)."""
        segs = range(len(self.segments)) if segment is None else [segment]
        F_max = float(F_max if F_max is not None else max(self.segments[j]["max_force"] for j in segs))
        out = []
        m0 = None
        for i, lam in enumerate(np.linspace(0.0, 1.0, steps + 1)):
            act = [None] * len(self.segments)
            for j in segs:
                act[j] = (direction_deg - self.dir_offset, lam * min(F_max, self.segments[j]["max_force"]))
            sol = self.solve(act, payload_g, gravity, m0_guess=m0)
            if not sol.ok:
                break
            m0 = sol.m0
            a, closed, where = self.assess(sol)
            gm, gu = a.governing()
            out.append(dict(load=lam * F_max, sol=sol, assess=a, contact=closed, contact_where=where,
                            governing=gm, util=gu))
            if progress:
                progress((i + 1) / (steps + 1))
            prog.step(i + 1, steps + 1, "Sweeping loads")
        return out

    def actuation(self, F, direction_deg=0.0, segment=None):
        """Same command for all segments (segment=None) or one segment, capped at each max_force."""
        segs = range(len(self.segments)) if segment is None else [segment]
        act = [None] * len(self.segments)
        for j in segs:
            act[j] = (direction_deg - self.dir_offset, min(F, self.segments[j]["max_force"]))
        return act

    def sweep_result(self, F_max=None, steps=None, direction_deg=0.0, segment=None, payload_g=0.0,
                     gravity=False, verbose=False):
        """Load sweep as an analysis.SweepResult (same interface as the planar models: limits,
        fatigue curve, report and UI work unchanged)."""
        from .analysis import SweepResult, StepResult, find_limits
        segs = range(len(self.segments)) if segment is None else [segment]
        F_max = float(F_max if F_max is not None else max(self.segments[j]["max_force"] for j in segs))
        n = int(steps or self.steps_default)
        st, m0 = [], None
        for k, F in enumerate(np.linspace(0.0, F_max, n + 1)):
            prog.step(k, n + 1, f"Load step {k + 1} of {n + 1}")
            sol = self.solve(self.actuation(F, direction_deg, segment), payload_g, gravity, m0_guess=m0)
            if not sol.ok:
                if verbose:
                    print(f"  tendon force={F:.3g} N: no converged equilibrium ({sol.message}) - stopping sweep")
                break
            m0 = sol.m0
            a, closed, where = self.assess(sol)
            touch, twhere = self_contact(self.rod, sol)
            st.append(StepResult(float(F), sol, a, float(sol.tip_angle_deg), sol.tip, bool(closed), where, twhere))
            if verbose:
                gm, gu = a.governing()
                print(f"  tendon force={F:8.3f} N: angle={sol.tip_angle_deg:7.2f} deg toward "
                      f"{(sol.bend_direction_deg + self.dir_offset) % 360:6.1f} deg, max util={gu:5.2f} ({gm})"
                      + ("  [gap closed]" if closed else "") + ("  [touches itself]" if touch else ""))
        sw = SweepResult("tendon force", "N", st)
        find_limits(sw, F_max)
        sw.warnings = list(self.warnings)
        return sw

    def tip_stiffness(self, F, direction_deg=0.0, segment=None, dF=None):
        """Lateral tip stiffness [N/mm] at command F, for a small tip force perpendicular to the tip
        tangent inside the bending plane (the softest direction for a bent robot). The probe force
        is scaled to the robot (rod.probe_force) so that it stays in the linear range."""
        act = self.actuation(F, direction_deg, segment)
        s0 = self.solve(act)
        R0 = s0.R[0]
        a = math.radians(direction_deg - self.dir_offset)
        bend = R0 @ np.array([math.cos(a), math.sin(a), 0.0])
        t = s0.tip_direction
        nvec = bend - (bend @ t) * t
        nvec /= np.linalg.norm(nvec)
        if dF is None:
            dF = probe_force(self.rod.elements, lambda el: min(fibers2d(el.section).EIy, fibers2d(el.section).EIz))
        f = dF * nvec
        guess = s0.m0 + np.cross(s0.tip - s0.r[0], f)       # + moment of the probe force about the base
        s1 = self.rod.solve(self.load_case(act, tip_force=f), m0_guess=guess)
        d = float(np.dot(s1.tip - s0.tip, nvec))
        return dF / d if (s1.ok and d > 1e-12) else float("nan")

    # ---------------------------------------------------------------- workspace & payload map
    def workspace(self, samples=200, payload_g=0.0, gravity=False, seed=1, progress=None, log=print, setup=None,
                  cancelled=None):
        """Monte-Carlo workspace: random bending direction and force per segment (force ~ sqrt(U) so
        that the samples cover the actuation disk evenly), plus the extreme actuations. For every
        sample: tip pose, max utilisation and governing failure mode; with a payload also the tip
        deflection it causes and the resulting stiffness.

        The poses are independent, so with setup = (function, args) that rebuilds this model (see
        parallel.rebuild_model) they are solved on several CPU cores; the results are the same."""
        from . import parallel
        rng = np.random.default_rng(seed)
        acts = [[(0.0, 0.0)] * len(self.segments)]
        for psi in np.arange(0, 360, 30):
            acts.append([(psi, sg["max_force"]) for sg in self.segments])
        while len(acts) < samples:
            acts.append([(float(rng.uniform(0, 360)), float(sg["max_force"] * math.sqrt(rng.uniform())))
                         for sg in self.segments])
        acts = acts[:samples]
        t0 = time.time()
        cnt = [0]

        def arrived(i, rec):
            cnt[0] += 1
            if progress:
                progress(cnt[0] / len(acts))
            if log and cnt[0] % max(1, len(acts) // 10) == 0:
                log(f"  workspace {cnt[0]}/{len(acts)} samples ({time.time() - t0:.0f} s)")

        pts = parallel.map_items(workspace_point, [(a, payload_g, gravity) for a in acts], context=self,
                                 setup=setup, label="Workspace pose", cancelled=cancelled, on_result=arrived,
                                 log=log)
        pts = [p for p in pts if p is not None]
        ok = [p for p in pts if p.get("ok") and "tip" in p]
        tips = np.array([p["tip"] for p in ok]) if ok else np.zeros((0, 3))
        safe = [p for p in ok if p["util"] < 1.0]
        summary = dict(samples=len(pts), converged=len(ok), safe=len(safe),
                       reach_mm=float(np.linalg.norm(tips - tips[0], axis=1).max()) if len(tips) else 0.0,
                       x_range=[float(tips[:, 0].min()), float(tips[:, 0].max())] if len(tips) else [0, 0],
                       y_range=[float(tips[:, 1].min()), float(tips[:, 1].max())] if len(tips) else [0, 0],
                       z_range=[float(tips[:, 2].min()), float(tips[:, 2].max())] if len(tips) else [0, 0],
                       payload_g=payload_g)
        if payload_g and safe:
            st = np.array([p.get("stiffness", np.nan) for p in safe if not p.get("axial_payload")])
            st = st[np.isfinite(st)]
            if len(st):
                summary.update(stiffness_min=float(st.min()), stiffness_median=float(np.median(st)),
                               stiffness_max=float(st.max()))
            ul = np.array([p.get("util_loaded", np.nan) for p in safe])
            summary["safe_with_payload"] = int(np.sum(ul < 1.0))
        return dict(points=pts, summary=summary, segments=[dict(length=s["length"], n=s["n"],
                    radius=s["radius"], max_force=s["max_force"]) for s in self.segments])


def workspace_point(model, task):
    """One workspace pose: (actuation, payload_g, gravity) -> record (see Multi3D.workspace)."""
    act, payload_g, gravity = task
    sol = model.solve(act, 0.0, gravity)
    rec = dict(actuation=[list(a) for a in act], ok=bool(sol.ok))
    if not sol.ok:
        return rec
    a, closed, _ = model.assess(sol)
    gm, gu = a.governing()
    rec.update(tip=sol.tip.tolist(), direction=sol.tip_direction.tolist(),
               angle=sol.tip_angle_deg, util=float(gu), governing=gm, contact=bool(closed),
               self_contact=bool(self_contact(model.rod, sol)[0]))
    if payload_g:
        F = np.array([0.0, -payload_g * G_MM, 0.0])
        guess = sol.m0 + np.cross(sol.tip - sol.r[0], F)
        sp = model.solve(act, payload_g, gravity, m0_guess=guess)
        if sp.ok:
            ap, _, _ = model.assess(sp)
            gmp, gup = ap.governing()
            d = float(np.linalg.norm(sp.tip - sol.tip))
            # a payload along the tip tangent loads the robot axially (not comparable with the
            # lateral stiffness of the other poses): flag it
            axial = abs(float(sol.tip_direction @ np.array([0.0, -1.0, 0.0]))) > 0.94
            rec.update(tip_loaded=sp.tip.tolist(), deflection=d, axial_payload=axial,
                       stiffness=float(payload_g * G_MM / d) if d > 1e-9 else float("inf"),
                       util_loaded=float(gup), governing_loaded=gmp)
        else:
            rec.update(deflection=float("nan"), stiffness=float("nan"), util_loaded=float("nan"))
    return rec

class TDCR3DModel(Multi3D):
    def __init__(self, design: dict, material_overrides: dict | None = None):
        self.d = design
        segs = design.get("segments") or []
        explicit = design.get("tendon") or []
        if not segs and not explicit:
            raise ValueError("a 3-D TDCR design needs [[segments]] or [[tendon]] tables")
        td = design.setdefault("tendons", {})
        ld = design.get("loads", {})
        hole_d = float(td.get("hole_diameter", 1.2))
        dflt = tdn.defaults_from(td, ld.get("max_tendon_force", 20.0), hole_d)
        dflt["pretension"] = float(td.get("pretension", 0.0))
        self.tendons = []
        ends, s_end = [], 0.0
        for j, sg in enumerate(segs):
            s_end += float(sg["length"])
            ends.append(s_end)
            n = int(sg.get("tendons", 0 if explicit else 3))
            r = float(sg.get("radius", td.get("offset", 5.0)))
            ph = float(sg.get("phase_deg", 0.0))
            fmax = float(sg.get("max_force", dflt["max_force"]))
            for k in range(n):
                a = ph + 360.0 * k / n
                y, z = r * math.cos(math.radians(a)), r * math.sin(math.radians(a))
                self.tendons.append(tdn.TendonDef(f"seg{j + 1}@{a % 360:.0f}", y, z, s_end, fmax, dflt["friction_mu"],
                                                  dflt["pretension"], dflt["knot_diameter"],
                                                  dflt["anchor_thickness"], anchor_tip=(j == len(segs) - 1)))
        if segs:
            self.L = s_end
        else:
            if "length" not in design.get("geometry", {}):
                raise ValueError("[geometry] length is needed when the tendons are given as [[tendon]] tables")
            self.L = float(design["geometry"]["length"])
        if explicit:
            more, warn = tdn.parse(explicit, self.L, dflt, holes=None, segment_ends=ends or None)
            self.tendons += more
        else:
            warn = []
        for t in self.tendons:
            t.y, t.z = t.u, t.v
        self.segments = tdn.segments(self.tendons, self.L)
        gen = {j: sg for j, sg in enumerate(segs)}
        for sg in self.segments:            # keep the [[segments]] description where it applies
            j = next((jj for jj, e in enumerate(ends) if abs(e - sg["s_end"]) < 1e-6), None)
            if j is not None and not explicit:
                sg.update(phase=float(gen[j].get("phase_deg", 0.0)))
        if self.segments and self.segments[-1]["s_end"] < self.L - 1e-6:
            warn.append(f"No tendon reaches the tip: the last {self.L - self.segments[-1]['s_end']:.0f} mm "
                        "are passive.")
        holes = [(t.y, t.z) for t in self.tendons]
        d2 = dict(design)
        d2["geometry"] = dict(design.get("geometry", {}), length=self.L)
        d2["tendons"] = dict(td, offset=self.segments[0]["radius"], antagonist=False)
        self.planar = _Sections(d2, holes, material_overrides)
        self.warnings = list(self.planar.warnings) + warn
        if self.planar.layout == "notched":
            self.warnings.append("Notched layout: the notches only open in one plane, so bending toward "
                                 "other directions is much stiffer. Use 'uniform' or 'disks' for 3-D robots.")
        for sg in self.segments:
            if sg["n"] < 3 and sg["n"] != 2:
                self.warnings.append(f"Segment {sg['index'] + 1} has {sg['n']} tendon(s): it can only bend "
                                     "toward its tendons. Use 2 (antagonistic pair, planar) or >= 3 for 3-D.")
        self.warnings += [w for w in tdn.check_segments(self.segments, self.tendons) if "two tendons" in w]
        self.ctx = self.planar.ctx
        ds = max(h for _, _, h in self.planar.rod.steps)
        self.rod = Rod3D(self.planar.rod.elements, float(design.get("geometry", {}).get("base_angle_deg", 90.0)),
                         ds_max=ds)
        self.name = design.get("name", "tdcr3d")
        self.steps_default = int(ld.get("steps", 20))
        self.anchor_material = self.planar.disk_mat if self.planar.layout == "disks" else self.planar.mat
        self._finish_tendons()

    def describe(self):
        lines = [f"3-D TDCR '{self.name}': {len(self.segments)} segment(s), total length {self.L:g} mm, "
                 f"layout {self.planar.layout}, backbone {self.planar.mat.name}"]
        for sg in self.segments:
            if "phase" in sg:
                lines.append(f"  segment {sg['index'] + 1}: {sg['length']:g} mm, {sg['n']} tendons at r={sg['radius']:g} mm "
                             f"({', '.join(f'{a % 360:.0f}' for a in sg['angles'])} deg), max {sg['max_force']:g} N")
            else:
                lines.append(f"  segment {sg['index'] + 1}: {sg['length']:g} mm (anchored at {sg['s_end']:g} mm), tendons "
                             + ", ".join(f"{self.tendons[i].name} at {self.tendons[i].angle:.0f} deg / "
                                         f"r={self.tendons[i].radius:g} mm" for i in sg["tendon_ids"])
                             + f", max {sg['max_force']:g} N")
        f2 = self.rod.elements[0].section._fibers2d
        lines.append(f"  section: EI {f2.EIy:.0f} / {f2.EIz:.0f} N mm^2, GJ {f2.GJ:.0f} N mm^2; "
                     f"friction mu={_span(t.mu for t in self.tendons)}, "
                     f"pretension {_span(t.pretension for t in self.tendons)} N")
        return "\n".join(lines)


def _span(values):
    """'0.1', or '0.1-0.15' when the tendons differ."""
    v = sorted(set(round(float(x), 9) for x in values)) or [0.0]
    return f"{v[0]:g}" if len(v) == 1 else f"{v[0]:g}-{v[-1]:g}"


def mode_label(m):
    if m and m.startswith("anchor_pullout"):
        return MODE_LABEL["anchor_pullout"] + m[len("anchor_pullout"):].replace("_seg", " (segment ") + (")" if "_seg" in m else "")
    return MODE_LABEL.get(m, m or "none")


def plot_workspace(ws, path, title=""):
    """Top view (X-Z) and side view (X-Y) of the tip workspace, coloured by max utilisation; with a
    payload a third panel shows tip stiffness."""
    from .report import plt
    pts = [p for p in ws["points"] if p.get("ok") and "tip" in p]
    if not pts:
        return None
    T = np.array([p["tip"] for p in pts])
    U = np.array([p["util"] for p in pts])
    has_pl = ws["summary"].get("payload_g") and any("stiffness" in p for p in pts)
    n = 3 if has_pl else 2
    fig, axs = plt.subplots(1, n, figsize=(5.2 * n, 4.8))
    cmap = plt.get_cmap("turbo")
    for ax, (i, j, lab) in zip(axs, ((0, 2, "top view: x / z [mm]"), (0, 1, "side view: x / y [mm]"))):
        sc = ax.scatter(T[:, i], T[:, j], c=np.clip(U, 0, 1.5), cmap=cmap, vmin=0, vmax=1.5, s=14)
        bad = U >= 1
        if bad.any():
            ax.scatter(T[bad, i], T[bad, j], facecolors="none", edgecolors="#e5484d", s=40, lw=1)
        ax.set_aspect("equal", adjustable="datalim")
        ax.set_title(lab)
        ax.plot([0], [0], "+", color="#f2f2f2", ms=10)
    fig.colorbar(sc, ax=axs[:2], label="max utilisation (>= 1 = failure, red ring)", shrink=0.85)
    if has_pl:
        St = np.array([np.nan if p.get("axial_payload") else p.get("stiffness", np.nan) for p in pts])
        ax = axs[2]
        ok = np.isfinite(St)
        lo, hi = (np.percentile(St[ok], [5, 95]) if ok.sum() > 2 else (None, None))
        sc2 = ax.scatter(T[ok, 0], T[ok, 2], c=St[ok], cmap="viridis", s=14, vmin=lo, vmax=hi)
        ax.set_aspect("equal", adjustable="datalim")
        ax.set_title(f"lateral tip stiffness, {ws['summary']['payload_g']:g} g payload [N/mm]")
        fig.colorbar(sc2, ax=ax, shrink=0.85)
    fig.suptitle(title or "Workspace")
    fig.savefig(path, dpi=130, bbox_inches="tight")
    plt.close(fig)
    return path
