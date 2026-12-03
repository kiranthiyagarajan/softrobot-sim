"""
Validation against a published, open-source printed TDCR: CoLI (Tang & Xiao, IROS 2026).

  paper : https://arxiv.org/abs/2606.20389
  CAD   : https://github.com/TangRobot/CoLI  (Apache-2.0) - CAD/Continuum_robot/Continuum_robot.3mf
  file  : examples/files/coli_tdcr_h2d.gcode.3mf = that 3MF sliced with the authors' own H2D profile
          (Bambu Studio CLI; only the printer start/end G-code templates were stubbed out)

Robot: 243 mm, 50 mm disks, TPU 95A hourglass backbone (30 walls) + 16 PLA spacer disks
(5 walls, 25 % grid), 15 joints of 16 mm pitch, 9 tendon holes, printed upright on a Bambu H2D.

Published measurements used here (Sec. III-A2 / IV-A1, Fig. 5A):
  * single joint, force gauge on the tendon-routing hole, 0.5 mm steps until the disks touch:
    approximately linear, slope ~3.2 N/mm, force slightly higher below 1 mm
  * disks touch at 30 deg per joint (design limit, curvature range [0, 40])
  * 15 h of operation, 1 kg payload: no structural damage reported

The simulation pulls one tendon (no friction, like the gauge test) and evaluates, for each joint
between two disk centres, the joint angle and the tendon-hole displacement
  dl = integral over the joint of (kappa * r - eps0) ds
which is what the force gauge measures.

    python validation/validate_coli.py            (about 4 min: reads 1225 layers of toolpaths)
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from softrobot_sim import loader                                   # noqa: E402
from softrobot_sim.part_model import PartModel                      # noqa: E402
from softrobot_sim.part_study import PartStudy                      # noqa: E402
from softrobot_sim.analysis import run_sweep, find_limits           # noqa: E402

FILE = ROOT / "examples" / "files" / "coli_tdcr_h2d.gcode.3mf"
OUT = ROOT / "validation" / "coli"

PAPER = {"slope_N_per_mm": 3.2, "contact_deg_per_joint": 30.0}


def joint_metrics(pm, sw, r):
    disk, cur = [], None
    for el in pm.elements:
        if el.kind.startswith("PLA"):                                # spacer disk slices
            cur = cur or [el.s0, el.s1]
            cur[1] = el.s1
        elif cur:
            disk.append(0.5 * (cur[0] + cur[1]))
            cur = None
    if cur:
        disk.append(0.5 * (cur[0] + cur[1]))
    rows = []
    for st in sw.steps:
        sol = st.sol
        th = np.interp(disk, sol.s, sol.theta)
        ds = np.diff(sol.s) if len(sol.s) == len(sol.s_mid) + 1 else np.gradient(sol.s)[:len(sol.s_mid)]
        dl = []
        for a, b in zip(disk[:-1], disk[1:]):
            m = (sol.s_mid >= a) & (sol.s_mid < b)
            dl.append(float(np.sum((np.abs(sol.kappa[m]) * r - sol.eps0[m]) * ds[m])))
        rows.append(dict(F=float(st.load), tip_deg=float(st.angle), joint_deg=np.degrees(np.diff(th)).tolist(),
                         dl_mm=dl, contact=bool(st.contact), contact_where=st.contact_where,
                         max_util={k: float(v[0]) for k, v in st.assess.max_util().items()}))
    return disk, rows


def main():
    t0 = time.time()
    user_cfg = loader.load_toml(loader.find_config(FILE))
    user_cfg.setdefault("tendons", {})["friction_mu"] = 0.0          # gauge test: no tendon friction
    vm = loader.voxelise_file(FILE, user_cfg)
    pm = PartModel(vm, loader.merge_cfg(user_cfg))
    st = PartStudy(pm)
    print(pm.describe())
    neck = min(pm.elements, key=lambda el: el.section.EI0)          # thinnest backbone section
    r = abs(float(neck.meta["tendon_y"][0]) - float(neck.section.y_c))
    loads = np.linspace(0.0, 60.0, 31)
    sw = run_sweep(pm.rod, st.load_case, loads, pm.ctx, "tendon force", "N", extra_checks=st._extra, verbose=True)
    find_limits(sw, loads[-1])
    disk, rows = joint_metrics(pm, sw, r)
    inner = slice(1, len(disk) - 2)                                  # joints away from base / tip
    F = np.array([x["F"] for x in rows])
    dl = np.array([np.mean(x["dl_mm"][inner]) for x in rows])
    ja = np.array([np.mean(x["joint_deg"][inner]) for x in rows])
    pre = np.array([not x["contact"] for x in rows])
    slope = float(np.polyfit(dl[pre], F[pre], 1)[0])
    secant_1mm = float(np.interp(1.0, dl, F))
    lim = sw.limits
    c = lim.get("contact")
    n_j = len(disk) - 1
    contact_deg = c["angle"] / n_j if c else None
    res = {
        "file": FILE.name, "tendon_offset_mm": r, "joints": n_j,
        "pitch_mm": float(np.median(np.diff(disk))),
        "model": {"slope_N_per_mm_0_to_contact": slope, "secant_N_per_mm_at_1mm": secant_1mm,
                  "contact_deg_per_joint": contact_deg, "contact_tendon_force_N": c["load"] if c else None,
                  "contact_total_deg": c["angle"] if c else None,
                  "governing": lim.get("governing"),
                  "limits": {k: {kk: (float(vv) if isinstance(vv, (int, float, np.floating)) else vv)
                                 for kk, vv in v.items()} for k, v in lim.items() if k != "governing"}},
        "paper": PAPER, "steps": rows, "seconds": round(time.time() - t0, 1),
    }
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(json.dumps(res, indent=1, default=float), encoding="utf-8")
    plot(F, dl, ja, pre, slope, contact_deg, c)
    print(f"\nper-joint stiffness (0..contact fit): model {slope:.2f} N/mm vs paper {PAPER['slope_N_per_mm']} N/mm"
          f" ({100 * (slope / PAPER['slope_N_per_mm'] - 1):+.0f} %)")
    if contact_deg:
        print(f"disk contact: model {contact_deg:.1f} deg/joint vs paper {PAPER['contact_deg_per_joint']} deg")
    print(f"written {OUT / 'results.json'} and {OUT / 'coli_validation.png'}")


def plot(F, dl, ja, pre, slope, contact_deg, c):
    from softrobot_sim.report import plt, FAIL_RED
    fig, ax = plt.subplots(1, 2, figsize=(11, 4.2))
    a = ax[0]
    a.plot(dl, F, "-o", ms=3, color="#4aa3ff", label="model (sliced file)")
    x_c = np.radians(PAPER["contact_deg_per_joint"]) * 21.0
    xx = np.linspace(0, x_c, 20)
    a.plot(xx, PAPER["slope_N_per_mm"] * xx, "--", color="#f2f2f2", label="paper: linear fit 3.2 N/mm")
    a.plot(xx, slope * xx, ":", color="#4aa3ff", alpha=0.8, label=f"model linear fit {slope:.2f} N/mm")
    a.set_xlabel("tendon-hole displacement per joint [mm]")
    a.set_ylabel("force at tendon hole [N]")
    a.set_title("Single-joint stiffness")
    a.legend()
    a = ax[1]
    a.plot(F, ja, "-o", ms=3, color="#4aa3ff", label="model: joint angle")
    a.axhline(PAPER["contact_deg_per_joint"], ls="--", color="#f2f2f2", label="paper: disks touch at 30 deg")
    if c:
        a.axvline(c["load"], color=FAIL_RED, lw=1, label=f"model: gap closes ({contact_deg:.1f} deg)")
    a.set_xlabel("tendon force [N]")
    a.set_ylabel("angle per joint [deg]")
    a.set_title("Disk contact limit")
    a.legend()
    fig.suptitle("CoLI (arXiv:2606.20389) - TPU 95A backbone + PLA disks, sliced H2D file")
    fig.tight_layout()
    fig.savefig(OUT / "coli_validation.png", dpi=130)


if __name__ == "__main__":
    main()
