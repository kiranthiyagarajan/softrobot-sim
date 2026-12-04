"""
Multi-segment, multi-tendon TDCR in 3-D (rod3d.Rod3D), with antagonistic tendons, workspace and
payload maps.

Design file (type = "tdcr3d"): the same [geometry] / [backbone] / [disks] / [tendons] / [print]
tables as a planar TDCR design, plus one [[segments]] table per segment:

    [[segments]]
    length = 80.0       # mm
    tendons = 3         # tendons ending at the end of this segment, equally spaced around the axis
    radius = 8.0        # mm from the axis
    phase_deg = 0.0     # angle of the first tendon (0 = +y, 90 = +z of the base section)
    max_force = 20.0    # N, largest actuation force of this segment

Tendon k of a segment sits at angle phase + 360 k / n and pulling it bends the robot toward that
angle. Tendons of distal segments run through (and also load) the proximal ones.

Actuation of a segment = (bending direction psi, force F): the tendon forces are the smallest
non-negative set whose moment equals that of one tendon with force F at angle psi, plus the
[tendons] pretension on every tendon (antagonistic co-contraction, which stiffens the robot).
"""
from __future__ import annotations

import math
import time

import numpy as np

from .analysis import contact_state
from .failure import MODE_LABEL
from .rod3d import Rod3D, LoadCase3D, Tendon3D, evaluate_3d, planar_equivalent
from .section import circle
from .tdcr import TDCRModel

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


class TDCR3DModel:
    def __init__(self, design: dict, material_overrides: dict | None = None):
        self.d = design
        segs = design.get("segments")
        if not segs:
            raise ValueError("tdcr3d design needs at least one [[segments]] table")
        td = design.setdefault("tendons", {})
        self.mu = float(td.get("friction_mu", 0.0))
        self.pretension = float(td.get("pretension", 0.0))
        self.segments = []
        s_end = 0.0
        holes = []
        self.tendon_info = []                 # (segment index, angle deg, y, z, s_end)
        for j, sg in enumerate(segs):
            Lj = float(sg["length"])
            s_end += Lj
            n = int(sg.get("tendons", 3))
            r = float(sg.get("radius", td.get("offset", 5.0)))
            ph = float(sg.get("phase_deg", 0.0))
            angles = [ph + 360.0 * k / n for k in range(n)]
            ids = []
            for a in angles:
                y, z = r * math.cos(math.radians(a)), r * math.sin(math.radians(a))
                ids.append(len(self.tendon_info))
                self.tendon_info.append((j, a % 360.0, y, z, s_end))
                holes.append((y, z))
            self.segments.append(dict(index=j, length=Lj, s_end=s_end, n=n, radius=r, phase=ph,
                                      angles=angles, tendon_ids=ids,
                                      max_force=float(sg.get("max_force", design.get("loads", {}).get("max_tendon_force", 20.0)))))
        self.L = s_end
        d2 = dict(design)
        d2["geometry"] = dict(design.get("geometry", {}), length=self.L)
        d2["tendons"] = dict(td, offset=self.segments[0]["radius"], antagonist=False)
        self.planar = _Sections(d2, holes, material_overrides)
        self.warnings = list(self.planar.warnings)
        if self.planar.layout == "notched":
            self.warnings.append("Notched layout: the notches only open in one plane, so bending toward "
                                 "other directions is much stiffer. Use 'uniform' or 'disks' for 3-D robots.")
        for sg in self.segments:
            if sg["n"] < 3 and sg["n"] != 2:
                self.warnings.append(f"Segment {sg['index'] + 1} has {sg['n']} tendon(s): it can only bend "
                                     "toward its tendons. Use 2 (antagonistic pair, planar) or >= 3 for 3-D.")
        self.ctx = self.planar.ctx
        ds = max(h for _, _, h in self.planar.rod.steps)
        self.rod = Rod3D(self.planar.rod.elements, float(design.get("geometry", {}).get("base_angle_deg", 90.0)),
                         ds_max=ds)
        self.name = design.get("name", "tdcr3d")

    # ---------------------------------------------------------------- actuation
    def tendon_forces(self, actuation):
        """actuation: list of (psi_deg, F) per segment -> force of every tendon."""
        from scipy.optimize import nnls
        F = np.full(len(self.tendon_info), self.pretension)
        for sg, act in zip(self.segments, actuation):
            if act is None:
                continue
            psi, Fm = act
            if Fm <= 0:
                continue
            ang = np.radians(sg["angles"])
            A = np.vstack([np.cos(ang), np.sin(ang)])
            b = Fm * np.array([math.cos(math.radians(psi)), math.sin(math.radians(psi))])
            f, _ = nnls(A, b)
            F[sg["tendon_ids"]] += f
        return F

    def load_case(self, actuation, payload_g=0.0, gravity=False, tip_force=None):
        F = self.tendon_forces(actuation)
        tendons = [Tendon3D(float(F[i]), y, z, self.mu, s_end=se, name=f"seg{j + 1}@{a:.0f}")
                   for i, (j, a, y, z, se) in enumerate(self.tendon_info)]
        tf = np.zeros(3)
        if payload_g:
            tf += np.array([0.0, -payload_g * G_MM, 0.0])        # robot points +Y: payload hangs along -Y
        if tip_force is not None:
            tf += np.asarray(tip_force, float)
        return LoadCase3D(tendons=tendons, tip_force=tuple(tf), gravity=(0.0, -9.81, 0.0) if gravity else None)

    def solve(self, actuation, payload_g=0.0, gravity=False, m0_guess=None):
        return self.rod.solve(self.load_case(actuation, payload_g, gravity), m0_guess=m0_guess)

    def assess(self, sol, lc=None):
        a = evaluate_3d(self.rod, sol, self.ctx)
        # tendon anchors at each segment end
        for sg in self.segments:
            ids = sg["tendon_ids"]
            if sol.tendon_force.size == 0:
                continue
            k = np.searchsorted(sol.s_mid, sg["s_end"]) - 1
            k = int(np.clip(k, 0, len(sol.s_mid) - 1))
            Fmax = float(sol.tendon_force[k, ids].max())
            if Fmax > 0:
                u, d = self.planar.anchor_check(Fmax)
                key = "anchor_pullout" if len(self.segments) == 1 else f"anchor_pullout_seg{sg['index'] + 1}"
                a.extra[key] = (u, f"segment {sg['index'] + 1}: {d}")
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
                act[j] = (direction_deg, lam * min(F_max, self.segments[j]["max_force"]))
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
        return out

    def actuation(self, F, direction_deg=0.0, segment=None):
        """Same command for all segments (segment=None) or one segment, capped at each max_force."""
        segs = range(len(self.segments)) if segment is None else [segment]
        act = [None] * len(self.segments)
        for j in segs:
            act[j] = (direction_deg, min(F, self.segments[j]["max_force"]))
        return act

    def sweep_result(self, F_max=None, steps=None, direction_deg=0.0, segment=None, payload_g=0.0,
                     gravity=False, verbose=False):
        """Load sweep as an analysis.SweepResult (same interface as the planar models: limits,
        fatigue curve, report and UI work unchanged)."""
        from .analysis import SweepResult, StepResult, find_limits
        segs = range(len(self.segments)) if segment is None else [segment]
        F_max = float(F_max if F_max is not None else max(self.segments[j]["max_force"] for j in segs))
        n = int(steps or self.d.get("loads", {}).get("steps", 20))
        st, m0 = [], None
        for F in np.linspace(0.0, F_max, n + 1):
            sol = self.solve(self.actuation(F, direction_deg, segment), payload_g, gravity, m0_guess=m0)
            if not sol.ok:
                if verbose:
                    print(f"  tendon force={F:.3g} N: no converged equilibrium ({sol.message}) - stopping sweep")
                break
            m0 = sol.m0
            a, closed, where = self.assess(sol)
            st.append(StepResult(float(F), sol, a, float(sol.tip_angle_deg), sol.tip, bool(closed), where))
            if verbose:
                gm, gu = a.governing()
                print(f"  tendon force={F:8.3f} N: angle={sol.tip_angle_deg:7.2f} deg toward "
                      f"{sol.bend_direction_deg:6.1f} deg, max util={gu:5.2f} ({gm})" + ("  [gap closed]" if closed else ""))
        sw = SweepResult("tendon force", "N", st)
        find_limits(sw, F_max)
        sw.warnings = list(self.warnings)
        return sw

    def tip_stiffness(self, F, direction_deg=0.0, segment=None, dF=0.05):
        """Lateral tip stiffness [N/mm] at command F, for a small tip force perpendicular to the tip
        tangent inside the bending plane (the softest direction for a bent robot)."""
        act = self.actuation(F, direction_deg, segment)
        s0 = self.solve(act)
        R0 = s0.R[0]
        a = math.radians(direction_deg)
        bend = R0 @ np.array([math.cos(a), math.sin(a), 0.0])
        t = s0.tip_direction
        nvec = bend - (bend @ t) * t
        nvec /= np.linalg.norm(nvec)
        s1 = self.rod.solve(self.load_case(act, tip_force=dF * nvec), m0_guess=s0.m0)
        d = float(np.dot(s1.tip - s0.tip, nvec))
        return dF / d if d > 0 else float("nan")

    # ---------------------------------------------------------------- workspace & payload map
    def workspace(self, samples=200, payload_g=0.0, gravity=False, seed=1, progress=None, log=print):
        """Monte-Carlo workspace: random bending direction and force per segment (force ~ sqrt(U) so
        that the samples cover the actuation disk evenly), plus the extreme actuations. For every
        sample: tip pose, max utilisation and governing failure mode; with a payload also the tip
        deflection it causes and the resulting stiffness."""
        rng = np.random.default_rng(seed)
        acts = [[(0.0, 0.0)] * len(self.segments)]
        for psi in np.arange(0, 360, 30):
            acts.append([(psi, sg["max_force"]) for sg in self.segments])
        while len(acts) < samples:
            acts.append([(float(rng.uniform(0, 360)), float(sg["max_force"] * math.sqrt(rng.uniform())))
                         for sg in self.segments])
        acts = acts[:samples]
        pts = []
        t0 = time.time()
        for i, act in enumerate(acts):
            sol = self.solve(act, 0.0, gravity)
            rec = dict(actuation=[list(a) for a in act], ok=bool(sol.ok))
            if sol.ok:
                a, closed, _ = self.assess(sol)
                gm, gu = a.governing()
                rec.update(tip=sol.tip.tolist(), direction=sol.tip_direction.tolist(),
                           angle=sol.tip_angle_deg, util=float(gu), governing=gm, contact=bool(closed))
                if payload_g:
                    F = np.array([0.0, -payload_g * G_MM, 0.0])
                    guess = sol.m0 + np.cross(sol.tip - sol.r[0], F)
                    sp = self.solve(act, payload_g, gravity, m0_guess=guess)
                    if sp.ok:
                        ap, _, _ = self.assess(sp)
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
            pts.append(rec)
            if progress:
                progress((i + 1) / len(acts))
            if log and (i + 1) % max(1, len(acts) // 10) == 0:
                log(f"  workspace {i + 1}/{len(acts)} samples ({time.time() - t0:.0f} s)")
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

    def describe(self):
        lines = [f"3-D TDCR '{self.name}': {len(self.segments)} segment(s), total length {self.L:g} mm, "
                 f"layout {self.planar.layout}, backbone {self.planar.mat.name}"]
        for sg in self.segments:
            lines.append(f"  segment {sg['index'] + 1}: {sg['length']:g} mm, {sg['n']} tendons at r={sg['radius']:g} mm "
                         f"({', '.join(f'{a % 360:.0f}' for a in sg['angles'])} deg), max {sg['max_force']:g} N")
        f2 = self.rod.elements[0].section._fibers2d
        lines.append(f"  section: EI {f2.EIy:.0f} / {f2.EIz:.0f} N mm^2, GJ {f2.GJ:.0f} N mm^2; "
                     f"friction mu={self.mu:g}, pretension {self.pretension:g} N")
        return "\n".join(lines)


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
