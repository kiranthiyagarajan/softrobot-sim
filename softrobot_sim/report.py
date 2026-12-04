"""Plots and a Markdown report for a load sweep."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.collections import LineCollection

from .failure import MODE_LABEL

MODE_COLORS = {
    "rupture": "#ff5c5c", "layer_separation": "#ffa23a", "tearing": "#d39a6a",
    "interlayer_shear": "#b18cff", "debond": "#ff7ad9", "tendon_cutting": "#c4c4c4",
    "anchor_pullout": "#d4d65a", "corner_layer_separation": "#3fd0d8", "wall_rupture": "#5aa9ff",
    "wall_layer_separation": "#5fd07a", "ballooning": "#f2f2f2", "contact": "#9ad0ff",
    "self_contact": "#ff9f43",
}
FAIL_RED = "#e5484d"

# dark theme matching the SoftRobot Sim UI
DARK_STYLE = {
    "figure.facecolor": "#2b2b2b", "savefig.facecolor": "#2b2b2b", "axes.facecolor": "#222222",
    "axes.edgecolor": "#5a5a5a", "axes.labelcolor": "#dcdcdc", "axes.titlecolor": "#ececec",
    "text.color": "#e3e3e3", "xtick.color": "#bdbdbd", "ytick.color": "#bdbdbd",
    "grid.color": "#555555", "legend.facecolor": "#2f2f2f", "legend.edgecolor": "#454545",
    "legend.labelcolor": "#dcdcdc", "legend.framealpha": 0.9,
    "axes.prop_cycle": matplotlib.cycler(color=["#4aa3ff", "#ffa23a", "#5fd07a", "#ff5c5c", "#b18cff",
                                                "#3fd0d8", "#d4d65a"]),
}


def apply_dark_style():
    plt.rcParams.update(DARK_STYLE)


apply_dark_style()


def _gov_step(sw):
    lim = sw.limits
    g = lim.get("governing")
    L = sw.loads
    if g is None:
        return len(sw.steps) - 1
    return int(min(np.searchsorted(L, lim[g]["load"]), len(L) - 1))


def plot_load_angle(sw, path, measured=None, title=""):
    fig, ax = plt.subplots(figsize=(7, 4.5))
    ax.plot(sw.loads, sw.angles, "-o", ms=3, color="#4aa3ff", label="model")
    if measured is not None:
        ax.plot(measured[0], measured[1], "s", color="#f2f2f2", ms=5, mfc="none", label="test print")
    for k, v in sw.limits.items():
        if k == "governing" or v["kind"] == "actuator":
            continue
        c = MODE_COLORS.get(k, "#9a9a9a")
        ax.axvline(v["load"], color=c, ls="--", lw=1)
        ax.annotate(f"{v['label']}\n{v['load']:.3g} {sw.load_unit}, {v['angle']:.0f} deg",
                    (v["load"], v["angle"]), fontsize=7, color=c, xytext=(4, -24),
                    textcoords="offset points")
    ax.set_xlabel(f"{sw.load_name} [{sw.load_unit}]")
    ax.set_ylabel("tip bending angle [deg]")
    ax.set_title(title or "Load vs bending angle")
    ax.grid(alpha=0.3)
    ax.legend(loc="upper left", fontsize=8)
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def plot_utilisation(sw, path):
    fig, ax = plt.subplots(figsize=(7, 4.5))
    for m, u in sw.util_curves().items():
        if np.nanmax(u) <= 1e-3:
            continue
        ax.plot(sw.loads, u, label=MODE_LABEL.get(m, m), color=MODE_COLORS.get(m))
    ax.axhline(1.0, color=FAIL_RED, lw=1.5)
    ax.text(sw.loads[0], 1.02, "failure", color=FAIL_RED, fontsize=8)
    ax.set_xlabel(f"{sw.load_name} [{sw.load_unit}]")
    ax.set_ylabel("utilisation (demand / capacity)")
    ax.set_title("Failure-mode utilisation")
    ax.grid(alpha=0.3); ax.legend(fontsize=7)
    top = max(1.3, min(5, max((np.nanmax(u) for u in sw.util_curves().values()), default=1) * 1.1))
    ax.set_ylim(0, top)
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def _point_util(step):
    a = step.assess
    tot = np.zeros(len(a.s_mid))
    for m, u in a.util.items():
        tot = np.maximum(tot, u)
    return tot


def plot_shapes(sw, path, n=6):
    fig, ax = plt.subplots(figsize=(6.5, 6.5))
    idx = np.unique(np.linspace(0, len(sw.steps) - 1, n).astype(int))
    norm = plt.Normalize(0, 1.0)
    lc = None
    for i in idx:
        st = sw.steps[i]
        sol = st.sol
        u = _point_util(st)
        pts = np.c_[sol.x, sol.y]
        segs = np.stack([pts[:-1], pts[1:]], axis=1)
        lc = LineCollection(segs, cmap="turbo", norm=norm, linewidths=3)
        lc.set_array(np.clip(u, 0, 1))
        ax.add_collection(lc)
        ax.annotate(f"{st.load:.3g} {sw.load_unit}", pts[-1], fontsize=7)
    allx = np.concatenate([sw.steps[i].sol.x for i in idx]); ally = np.concatenate([sw.steps[i].sol.y for i in idx])
    pad = 0.1 * max(np.ptp(allx), np.ptp(ally), 1)
    ax.set_xlim(allx.min() - pad, allx.max() + pad); ax.set_ylim(ally.min() - pad, ally.max() + pad)
    ax.set_aspect("equal"); ax.grid(alpha=0.3)
    ax.set_xlabel("x [mm]"); ax.set_ylabel("y [mm]")
    cb = fig.colorbar(lc, ax=ax, shrink=0.7)
    cb.set_label("max utilisation along body (1 = failure)")
    ax.set_title("Deformed shapes (colour = how close to failure)")
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def plot_along_length(sw, model, path, step_index=None):
    i = _gov_step(sw) if step_index is None else step_index
    st = sw.steps[i]
    a = st.assess
    s = a.s_mid
    fig, axs = plt.subplots(3, 1, figsize=(9, 8), sharex=True)
    axs[0].plot(s, 100 * a.local_strain_top, label="+y surface (tendon / chamber side)", lw=1)
    axs[0].plot(s, 100 * a.local_strain_bot, label="-y surface", lw=1)
    axs[0].set_ylabel("local tensile strain [%]\n(incl. Kt, Neuber)")
    axs[0].legend(fontsize=7); axs[0].grid(alpha=0.3)
    kp = np.array([model.rod.elements[e].meta.get("Kt_pos", 1.0) for e in st.sol.elem])
    kn = np.array([model.rod.elements[e].meta.get("Kt_neg", 1.0) for e in st.sol.elem])
    axs[1].plot(s, kp, label="Kt +y", lw=1); axs[1].plot(s, kn, label="Kt -y", lw=1)
    axs[1].set_ylabel("stress concentration Kt"); axs[1].grid(alpha=0.3); axs[1].legend(fontsize=7)
    for m, u in a.util.items():
        if u.max() > 1e-3:
            axs[2].plot(s, u, label=MODE_LABEL.get(m, m), color=MODE_COLORS.get(m), lw=1)
    axs[2].axhline(1, color=FAIL_RED)
    axs[2].set_ylabel("utilisation"); axs[2].set_xlabel("arc length from base s [mm]")
    axs[2].grid(alpha=0.3); axs[2].legend(fontsize=7)
    fig.suptitle(f"Where stress concentrates - at {st.load:.3g} {sw.load_unit} ({st.angle:.0f} deg)")
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def plot_critical_section(sw, model, path, step_index=None):
    i = _gov_step(sw) if step_index is None else step_index
    st = sw.steps[i]
    a = st.assess
    u = _point_util(st)
    j = int(np.argmax(u))
    el = model.rod.elements[st.sol.elem[j]]
    if getattr(st.sol, "u", None) is not None and np.ndim(st.sol.u) == 2:     # 3-D: rotate to the bending axis
        from .rod3d import planar_equivalent
        vrod, _ = planar_equivalent(model.rod, st.sol)
        el = vrod.elements[j]
    sec = el.section
    e0, k = st.sol.eps0[j], st.sol.kappa[j]
    S = sec.stress_map(e0, k)
    fill = sum(f for _, f in sec.frac_maps)
    fig, axs = plt.subplots(1, 2, figsize=(10, 4.5))
    Y, Z = sec.Y, sec.Z
    fm = fill.ravel() > 0.02
    sc = axs[0].scatter(Z.ravel()[fm], Y.ravel()[fm], c=np.clip(fill.ravel()[fm], 0, 1), s=4, marker="s", cmap="gray",
                        vmin=0, vmax=1)
    if sec.cavity_mask is not None and sec.cavity_mask.any():
        axs[0].scatter(Z[sec.cavity_mask], Y[sec.cavity_mask], s=4, marker="s", color="#4aa3ff", label="pressurised")
        axs[0].legend(fontsize=7)
    axs[0].set_title(f"printed material fill - {el.kind}")
    fig.colorbar(sc, ax=axs[0], shrink=0.8, label="fill fraction")
    m = ~np.isnan(S)
    vmax = np.nanmax(np.abs(S)) if m.any() else 1
    sc2 = axs[1].scatter(Z[m], Y[m], c=S[m], s=4, marker="s", cmap="coolwarm", vmin=-vmax, vmax=vmax)
    fig.colorbar(sc2, ax=axs[1], shrink=0.8, label="axial stress [MPa]")
    axs[1].set_title(f"axial stress at s={a.s_mid[j]:.1f} mm ({st.load:.3g} {sw.load_unit})")
    for ax in axs:
        ax.set_aspect("equal"); ax.set_xlabel("z (lateral) [mm]"); ax.set_ylabel("y (bending dir) [mm]")
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)


def plot_profile(model, path):
    """Side profile of the part along its axis (printed geometry as the model sees it)."""
    if not hasattr(model, "profile"):
        return False
    p = model.profile
    s = 0.5 * (model.s_edges[1:] + model.s_edges[:-1])
    fig, ax = plt.subplots(figsize=(9, 3.2))
    ax.fill_between(s, p["bot"], p["top"], color="#3b5a7a", step="mid", label="material envelope (y)")
    for v in getattr(model, "lumens", []):
        pass
    if model.active is not None:
        ty = np.array([el.meta["tendon_y"][0] for el in model.elements])
        ax.plot(s, ty, "-", color="#ffc857", lw=1, label="active tendon")
    kt = np.maximum(p["kt_pos"], p["kt_neg"])
    hot = kt > 1.01
    ax.scatter(s[hot], np.where(p["kt_pos"][hot] >= p["kt_neg"][hot], p["top"][hot], p["bot"][hot]),
               c=kt[hot], cmap="autumn_r", s=8, label="stress raiser (Kt)")
    ax.set_xlabel("arc length from base s [mm]"); ax.set_ylabel("y [mm]")
    ax.set_title("Part profile in the bending plane (from file)")
    ax.legend(fontsize=7, loc="upper right"); ax.grid(alpha=0.3)
    fig.tight_layout(); fig.savefig(path, dpi=130); plt.close(fig)
    return True


# ====================================================================== markdown
def write_report(sw, model, outdir, title, extra_lines=(), measured=None, materials_note=""):
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    plot_load_angle(sw, out / "load_vs_angle.png", measured=measured, title=title)
    plot_utilisation(sw, out / "utilisation.png")
    plot_shapes(sw, out / "shapes.png")
    plot_along_length(sw, model, out / "along_length.png")
    plot_critical_section(sw, model, out / "critical_section.png")
    has_prof = plot_profile(model, out / "profile.png")

    lim = sw.limits
    g = lim.get("governing")
    lines = [f"# {title}", ""]
    lines += ["## Model", "```", model.describe(), "```", ""]
    lines += list(extra_lines)
    if materials_note:
        lines += [materials_note, ""]
    lines += ["## Result summary", ""]
    if g:
        G = lim[g]
        lines += [f"**Governing limit: {G['label']}** at **{G['load']:.3g} {sw.load_unit}** "
                  f"-> usable bending angle **{G['angle']:.1f} deg**",
                  f"(location: {G.get('where','')})", ""]
    lines += [f"| limit | {sw.load_name} [{sw.load_unit}] | tip angle [deg] | where |", "|---|---|---|---|"]
    for k, v in sorted(((k, v) for k, v in lim.items() if k != "governing"), key=lambda kv: kv[1]["load"]):
        lines.append(f"| {v['label']} | {v['load']:.3g} | {v['angle']:.1f} | {v.get('where','')} |")
    lines += ["", "Peak utilisation at the end of the sweep "
              f"({sw.loads[-1]:.3g} {sw.load_unit}, {sw.angles[-1]:.1f} deg):", "",
              "| mode | utilisation | location |", "|---|---|---|"]
    for m, (u, s, d) in sorted(sw.steps[-1].assess.max_util().items(), key=lambda kv: -kv[1][0]):
        loc = (f"s={s:.1f} mm, " if math.isfinite(s) else "") + d
        lines.append(f"| {MODE_LABEL.get(m, m)} | {u:.2f} | {loc} |")
    lines += ["", "## Load - angle table", "", f"| {sw.load_name} [{sw.load_unit}] | angle [deg] | tip x | tip y | max util |",
              "|---|---|---|---|---|"]
    for st in sw.steps:
        gm, gu = st.assess.governing()
        lines.append(f"| {st.load:.3g} | {st.angle:.1f} | {st.tip[0]:.1f} | {st.tip[1]:.1f} | {gu:.2f} |")
    if sw.warnings:
        lines += ["", "## Warnings", ""] + [f"- {w}" for w in sw.warnings]
    lines += ["", "## Figures", "", "![load vs angle](load_vs_angle.png)", "![utilisation](utilisation.png)",
              "![shapes](shapes.png)", "![along length](along_length.png)",
              "![critical section](critical_section.png)"]
    if has_prof:
        lines.append("![profile](profile.png)")
    lines += ["", "## How to read this", "",
              "- *Utilisation* = demand / capacity for each failure mode; 1.0 = predicted failure.",
              "- *Layer-line separation* uses the stress normal to the print layers (orientation from the "
              "sliced file) against the interlayer strength, including the layer-valley micro-notch.",
              "- *Kt* values come from the measured notch/shoulder geometry (Neuber), local strain from "
              "Neuber's rule on the nonlinear material curve.",
              "- Material values are library defaults unless a calibrated material is named in the config: "
              "run `calibrate.py` with your test-print data to tighten predictions."]
    (out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    return out / "report.md"
