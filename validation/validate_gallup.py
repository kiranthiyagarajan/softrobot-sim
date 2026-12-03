"""
Validation: large bending of printed TPU (NinjaFlex 85A) cantilevers.

  Gallup, ... "Predicting the Bending of 3D Printed Hyperelastic Polymer Components",
  Polymers 2023, 15(2), 368, https://doi.org/10.3390/polym15020368 (CC BY 4.0)

Specimens (Table A1): rectangular NinjaFlex beams, free length l, height h (bending), width w,
printed 100 % infill, 0.32 mm layers, 0.5 mm nozzle (Lulzbot Taz Mini 2). One end clamped, the other
end held in a rigid bracket (weight P_B, centre of mass a_B beyond the tip); weights P_W hang from the
bracket at a_W (Table A2). Measured tip positions were digitised from Fig. 7 (axis-calibrated pixel
positions of the marker centres, reading uncertainty about +-0.02 mm; error bars in the paper are
+-0.1 to +-0.5 mm):
  * Specimen 15 (stiff):    l=10, h=3.6, w=12 mm, loads 20..120 g
  * Specimen 1 (flexible):  l=10, h=1.8, w=8 mm,  loads 5..50 g
The paper's own errors (Fig. 8, Z = mean tip-position error / (l + a_W), bracket-only position as
datum): MEB 0.030 / FEA 0.013 for specimen 1, MEB 0.0095 / FEA 0.0063 for specimen 15.

The simulator runs each case with
  (1) the library TPU_85A (manufacturer modulus 12 MPa, not calibrated) and
  (2) the modulus the authors measured on their own printed NinjaFlex (9.45 MPa), i.e. what
      `calibrate.py tensile` would give from their coupons.
The bracket is modelled as a rigid extension whose two halves carry the bracket weight so that its
total and centre of mass match Table A2.

    python validation/validate_gallup.py
"""
from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from softrobot_sim.materials import get_material                       # noqa: E402
from softrobot_sim.section import Section, rect                         # noqa: E402
from softrobot_sim.rod import Rod, Element, LoadCase                    # noqa: E402

G = 9.81e-3            # N per gram

SPECIMENS = {
    15: dict(l=10.0, h=3.6, w=12.0, walls=3, bracket_g=3.41, a_B=10.4, a_W=16.87,
             loads_g=[0, 20, 40, 60, 80, 100, 120],
             exp=[(10.000, -0.048), (9.984, -0.312), (10.014, -0.602), (9.948, -0.951), (9.906, -1.398),
                  (9.827, -1.805), (9.775, -2.132)],
             paper_Z={"MEB": 0.0095, "FEA": 0.0063}),
    1: dict(l=10.0, h=1.8, w=8.0, walls=2, bracket_g=3.88, a_B=9.3, a_W=17.86,
            loads_g=[0, 5, 10, 15, 20, 25, 30, 35, 40, 45, 50],
            exp=[(9.955, -0.544), (9.956, -1.485), (9.721, -2.401), (9.562, -3.201), (9.263, -3.966),
                 (9.036, -4.514), (8.870, -4.976), (8.677, -5.330), (8.530, -5.610), (8.377, -5.833),
                 (8.229, -6.263)],
            paper_Z={"MEB": 0.030, "FEA": 0.013}),
}
MEASURED_E = 9.45      # MPa, authors' tensile test of printed NinjaFlex (Sec. 2.3 / 3)


def build_rod(sp, tpu):
    l, h, w, aW, aB = sp["l"], sp["h"], sp["w"], sp["a_W"], sp["a_B"]
    beam = Section("beam", (-h / 2, h / 2), (-w / 2, w / 2), ny=181, nz=61).add(
        rect(-h / 2, h / 2, -w / 2, w / 2), tpu).finalize()
    # rigid bracket in two halves: masses m1, m2 so that the total and the centre of mass match
    mB = sp["bracket_g"] * 1e-3                                  # kg
    m2 = (aB - aW / 4) / (aW / 2) * mB
    m1 = mB - m2
    side = 6.0
    elems = [Element(0.0, l, beam, "TPU beam")]
    for k, (m, s0, s1) in enumerate(((m1, l, l + aW / 2), (m2, l + aW / 2, l + aW))):
        rho = m / ((s1 - s0) * side * side * 1e-9)              # kg/m^3
        mat = tpu.copy(name=f"bracket{k}", model="elastoplastic", E=2.0e5, yield_stress=1e9, density=rho)
        sec = Section(f"bracket{k}", (-side / 2, side / 2), (-side / 2, side / 2), ny=41, nz=41).add(
            rect(-side / 2, side / 2, -side / 2, side / 2), mat).finalize()
        elems.append(Element(s0, s1, sec, "bracket"))
    return Rod(elems, base_angle_deg=0.0, ds_max=0.05)


def simulate(sp, tpu):
    rod = build_rod(sp, tpu)
    pts, m0 = [], None
    for g in sp["loads_g"]:
        sol = rod.solve(LoadCase(tip_force=(0.0, -g * G), gravity=(0.0, -9.81)), m0_guess=m0)
        if not sol.ok:
            raise RuntimeError(f"no equilibrium at {g} g: {sol.message}")
        m0 = getattr(sol, "m0", None)
        pts.append((float(np.interp(sp["l"], sol.s, sol.x)), float(np.interp(sp["l"], sol.s, sol.y))))
    return np.array(pts)


def z_error(model, exp, L):
    """Paper's Z: mean distance between model and experiment, both relative to the bracket-only datum."""
    dm = model[1:] - model[0]
    de = exp[1:] - exp[0]
    return float(np.mean(np.hypot(*(dm - de).T)) / L)


def main():
    lib = get_material("TPU_85A")
    cal = lib.copy(name="TPU_85A@Gallup", modulus_scale=MEASURED_E / lib.initial_modulus())
    out = {}
    for sid, sp in SPECIMENS.items():
        exp = np.array(sp["exp"])
        L = sp["l"] + sp["a_W"]
        reach = float(np.hypot(*exp.T).max())
        rec = {"exp": exp.tolist(), "paper_Z": sp["paper_Z"], "max_measured_tip_distance_mm": reach}
        print(f"\nSpecimen {sid}: l={sp['l']} h={sp['h']} w={sp['w']} mm, loads {sp['loads_g'][1]}..{sp['loads_g'][-1]} g")
        print(f"  farthest measured tip point is {reach:.2f} mm from the clamp (beam length {sp['l']} mm)"
              + ("  -> clamp/end compliance: the measured tip moves beyond an inextensible beam's reach"
                 if reach > sp["l"] * 1.01 else ""))
        for tag, mat in (("library 12 MPa", lib), ("measured 9.45 MPa", cal)):
            mdl = simulate(sp, mat)
            Z = z_error(mdl, exp, L)
            Zabs = float(np.mean(np.hypot(*(mdl[1:] - exp[1:]).T)) / L)
            dy = (mdl[-1, 1] - mdl[0, 1]) / (exp[-1, 1] - exp[0, 1]) - 1
            # vertical deflection added by the weights, per load (bracket-only position as datum)
            vm, ve = mdl[1:, 1] - mdl[0, 1], exp[1:, 1] - exp[0, 1]
            big = np.abs(ve) > 0.5                              # skip sub-0.5 mm points (camera noise)
            dv = float(np.mean(np.abs(vm[big] - ve[big]) / np.abs(ve[big])))
            rec[tag] = {"model": mdl.tolist(), "Z": Z, "Z_abs": Zabs, "max_load_deflection_error": float(dy),
                        "mean_abs_vertical_error": dv}
            print(f"  {tag:18s}: Z = {Z:.4f} (absolute positions {Zabs:.4f}); vertical deflection: "
                  f"{100 * dy:+.1f} % at max load, mean |error| {100 * dv:.1f} %")
        print(f"  paper's own models: MEB Z = {sp['paper_Z']['MEB']}, FEA Z = {sp['paper_Z']['FEA']}")
        out[sid] = rec
    (ROOT / "validation" / "gallup").mkdir(parents=True, exist_ok=True)
    (ROOT / "validation" / "gallup" / "results.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    plot(out)
    print(f"\nwritten validation/gallup/results.json and validation/gallup/gallup_validation.png")


def plot(out):
    from softrobot_sim.report import plt
    fig, axs = plt.subplots(1, 2, figsize=(10, 5.2))
    for ax, sid in zip(axs, (15, 1)):
        r = out[sid]
        e = np.array(r["exp"])
        ax.plot(e[:, 0], e[:, 1], "o", color="#f2f2f2", ms=5, label="experiment (digitised, Fig. 7)")
        for tag, col, ls in (("library 12 MPa", "#4aa3ff", "-"), ("measured 9.45 MPa", "#f58113", "--")):
            m = np.array(r[tag]["model"])
            ax.plot(m[:, 0], m[:, 1], ls, marker=".", color=col, label=f"simulator, {tag} (Z={r[tag]['Z']:.3f})")
        ax.set_title(f"Specimen {sid}  (paper: MEB Z={r['paper_Z']['MEB']}, FEA Z={r['paper_Z']['FEA']})")
        ax.set_xlabel("tip x [mm]")
        ax.set_ylabel("tip y [mm]")
        ax.legend(fontsize=8)
    fig.suptitle("Printed NinjaFlex cantilevers (Gallup et al., Polymers 2023) - tip path under load")
    fig.tight_layout()
    fig.savefig(ROOT / "validation" / "gallup" / "gallup_validation.png", dpi=130)


if __name__ == "__main__":
    main()
