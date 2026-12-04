# Validation and verification

This page lists every accuracy claim made for SoftRobot Sim, with the evidence, its source and the
command to reproduce it. The numbers below were produced by the scripts in `validation/`. They write
their raw results to `validation/**/results*.json`, and the app shows the same summary under
**Help → Validation & accuracy**.

![Validation summary in the app](img/ui_validation.jpg)

| ID | What is checked | Against | Result | Script |
|---|---|---|---|---|
| A | Rod solvers (planar and 3-D), sections, loads | exact / independent solutions (38 cases) | **38/38 pass**, max error 0.033 % planar, 0.42 % 3-D | `validation/verify_analytic.py` |
| B1 | Full pipeline on a published printed TDCR (sliced file → result) | CoLI, Tang & Xiao 2026 (measured) | stiffness **+3 %**, contact angle **30.5° vs 30°** | `validation/validate_coli.py` |
| B2 | Large deflection of printed TPU | Gallup et al. 2023, NinjaFlex cantilevers (measured) | error Z **0.007 / 0.020**, within the authors' own FEA–beam range | `validation/validate_gallup.py` |
| C | Rod solver vs an independent code | PyElastica (Cosserat dynamics), CoLI stiffness profile | tip angle within **0.3° (≤ 0.2 %)** up to 147° | `validation/crosscheck_pyelastica.py` |
| D | Material library | Manufacturer datasheets | consistent; Z-strength factor conservative | n/a |
| E | Virtual slicer (print-settings study) | Real Bambu Studio slices | bend angle within **1–5 %**, volume within **2–4 %** | n/a (manual, see below) |
| F | Calibration pipeline | Synthetic data with a known answer | stiffness factor **0.795 vs 0.80**, μ **0.183 vs 0.18** | `calibrate.py bending` on `test_data/examples/` |

**What this does and does not show.**
- **A and C** test the mechanics engine: that the equations are solved correctly.
- **B1 and B2** test the whole model, materials included, against real printed parts.
- With uncalibrated library materials, stiffness and angles came within about 3–10 % of measurements
  for both published datasets.
- Failure loads (layer separation, tearing) have **not** been validated against measured failures,
  because the published sources do not report them. Treat absolute failure loads as indicative until
  you calibrate them with your own prints (see [TEST_PROCEDURE.md](TEST_PROCEDURE.md)). Failure
  *locations* and the *ranking* of designs are more reliable than absolute failure loads.

Requirements: `pip install -r requirements.txt`. C additionally needs `pip install pyelastica`. B1 takes
2–3 minutes, because it voxelises a 25 MB sliced file. C takes about 9 minutes (2 to voxelise, 7 to relax).

---

## A. Analytic and independent solutions

```powershell
python validation/verify_analytic.py
```

Each case uses linear-elastic material (so the textbook formula applies) and a section built by the
same `Section` class that the part pipeline uses.

| Case | Reference | Cases | Max error | Tolerance |
|---|---|---|---|---|
| A1 Tendon, no friction → circular arc | κ = F·r/EI, θ = κL | F = 0.5, 5, 30 N (θ up to 223°) | 0.0000 % | 0.2 % |
| A2 Tendon with capstan friction | θ(s) = ln(1 + μks)/μ; tip tension F·e^(−μθ) | μ = 0.1, 0.3 | 0.0067 % | 0.5 % |
| A3 Large-deflection cantilever (elastica), dead tip load | independent `scipy.solve_bvp` solution | PL²/EI = 0.5, 2, 5, 10 (tip rotation up to 82°) | 0.033 % | 0.3 % |
| A4 Self-weight cantilever | δ = qL⁴/8EI | 1 case | 0.0004 % | 0.5 % |
| A5 Pressurised off-centre cavity (follower load), and the section EI of a tube with an offset bore | κ = p·A_c·e/EI; parallel-axis formula | 2 | 0.0079 % | 0.5–1 % |
| A6 TPU + PLA bilayer section | transformed-section neutral axis and EI | 2 | 0.0044 % | 1 % |
| A7 Axial follower compression | ε₀ = −F/EA | 1 | 0.0000 % | 0.2 % |
| A8 3-D: tendon at any angle around a round rod | same circular arc, bent toward the tendon | tendon at 30° and 135° | 0.0000 % (angle and direction) | 0.3 % / 0.1 % |
| A9 3-D: torsion of a circular rod | θ = TL/GJ | T = 20 N·mm | 0.42 % | 1 % |
| A10 3-D: large-deflection cantilever loaded out of the planar plane | elastica (`scipy.solve_bvp`), rotated | PL²/EI = 2, 5 | 0.041 % | 0.5 % |
| A11 3-D: tendon ending mid-length plus a full-length tendon at 90° | composition of the two exact arc rotations | 1 | 0.0000 % | 0.3 % |
| A12 3-D solver vs planar solver on a printed notched TDCR | planar solver (nonlinear TPU, gap contact) | F = 5, 15 N (53°, 151°) | 0.11 % | 0.5 % |

A8–A12 check the spatial rod (`softrobot_sim/rod3d.py`) used for multi-segment robots: tendon geometry
in any direction, torsion, out-of-plane large deflection, tendons that end part-way, and that it
reproduces the planar solver (nonlinear material, contact) when the bending stays in one plane.

**Fatigue and creep** use published law forms (Lake–Thomas crack growth, Basquin–Goodman, log-time
creep). Their coefficients are placeholders and are **not validated** against printed-TPU tests. The
calibration routines recover known coefficients from synthetic data (creep C = 0.1000 from
`test_data/examples/creep_hold_example.csv`, generated with C = 0.10). Calibrate both with your own
prints before trusting absolute cycle counts or drift. **Inverse design** re-uses the validated forward
model for every candidate, so it adds no new model error, but it is only as good as the forward model.

The raw output is in `validation/results_analytic.json`.

---

## B1. CoLI: a published, printed TPU + PLA tendon-driven robot

```powershell
python validation/validate_coli.py
```

**Source.** Tang & Xiao, *CoLI*, IROS 2026, [arXiv:2606.20389](https://arxiv.org/abs/2606.20389).
CAD comes from [github.com/TangRobot/CoLI](https://github.com/TangRobot/CoLI) under Apache-2.0
(see `validation/coli/SOURCE.md`).

**The robot.** A 243 mm TDCR: a TPU 95A hourglass backbone with 16 PLA spacer disks, printed in one go
on a Bambu H2D. The authors' 3MF was sliced unchanged with their own print profile (Bambu Studio 2.5
CLI), producing `examples/files/coli_tdcr_h2d.gcode.3mf`.

**Test.** The script repeats their single-joint test: a pull on the tendon hole until neighbouring
disks touch. The simulator reads the sliced file (toolpaths → voxels → sections), using the
uncalibrated library `TPU_95A` and `PLA` with friction set to 0.

| Quantity | Paper (measured) | Simulator |
|---|---|---|
| Joint stiffness, linear fit from 0 to contact | ≈ 3.2 N/mm | **3.29 N/mm (+3 %)** |
| Small deformation | "slightly higher below 1 mm" | 4.16 N/mm secant at 1 mm, softening after |
| Disks touch at | 30° per joint | **30.5° per joint** (39 N tendon force) |
| 15 h operation with a 1 kg payload | no damage | no failure predicted at contact (layer separation 0.45, debond 0.27) |

**Sensitivity.** The stiffness depends on the TPU grade. With `TPU_90A` the same file gives 2.4 N/mm,
and with `TPU_98A` it gives 6.5 N/mm. The contact angle is geometric: 30.3–30.5° for all three grades.

**Limits of this comparison.**
- The paper publishes no tendon-force vs tip-angle curve, so only joint-level behaviour is compared.
- The durability row is a consistency check, not a validation, because the operating tendon forces
  are not published.
- The model's highest utilisation at contact is tendon wear at the PLA hole exits (0.86).

**A model fix found by this test.** Gaps used to "close" when the gap fibre at a *single* slice
reached −100 % strain. In an hourglass neck the curvature concentrates mid-gap, so contact was
predicted at 11.6° per joint. Gaps now close when the outer-edge shortening *integrated over the
whole gap* equals the gap length (`PartModel._gap_closure`, `analysis.contact_state`). All other
example and design results were regression-checked and are unchanged.

The figure is `validation/coli/coli_validation.png` and the data is `validation/coli/results.json`.

---

## B2. Printed NinjaFlex 85A cantilevers, large deflection

```powershell
python validation/validate_gallup.py
```

**Source.** Gallup et al., "Predicting the Bending of 3D Printed Hyperelastic Polymer Components",
*Polymers* 2023, 15(2), 368, [doi:10.3390/polym15020368](https://doi.org/10.3390/polym15020368)
(CC BY 4.0).

**Test.** Rectangular printed NinjaFlex beams were clamped at one end. A rigid bracket at the tip
carried hanging weights. The measured tip positions were digitised from the paper's Fig. 7
(axis-calibrated pixel positions, reading uncertainty about ±0.02 mm; the paper's error bars are
±0.1 to ±0.5 mm). The bracket is modelled as a rigid extension with the paper's mass and centre of
mass (Table A2).

**Error measure.** Z is the paper's own measure: mean tip-position error ÷ (beam + bracket length),
with the bracket-only position as the datum.

| Specimen | Simulator Z (library TPU_85A, 12 MPa) | Paper MEB Z | Paper FEA Z | Deflection at max load | Mean vertical error |
|---|---|---|---|---|---|
| 15 (l 10, h 3.6, w 12 mm; 0–120 g) | **0.0072** | 0.0095 | 0.0063 | +6.1 % | 20 %* |
| 1 (l 10, h 1.8, w 8 mm; 0–50 g) | **0.0197** | 0.030 | 0.013 | −10.2 % | 8.0 % |

\* Specimen 15 deflects less than 2.2 mm in total, so the relative error is dominated by
sub-millimetre points.

**Findings.**
- With the uncalibrated library material, the simulator's error falls between the authors' beam model
  (MEB) and their FEA.
- Specimen 1's measured tip ends up 10.34 mm from the clamp of a 10 mm beam, so the clamp or the
  specimen ends were compliant. The authors' FEA shows the same excess tip retraction.
- With the authors' *tensile-coupon* modulus (9.45 MPa) the fit gets worse: Z = 0.0192 and 0.0320.
  The lesson for calibration is to **calibrate stiffness from a bend test, not from tensile coupons**
  (see [TEST_PROCEDURE.md](TEST_PROCEDURE.md)).

The figure is `validation/gallup/gallup_validation.png` and the data is `validation/gallup/results.json`.

---

## C. Independent code (PyElastica)

```powershell
pip install pyelastica
python validation/crosscheck_pyelastica.py [--vm-cache coli_vm.pkl]
```

[PyElastica](https://github.com/GazzolaLab/PyElastica) 1.0 is an independent Cosserat-rod code that
solves rod dynamics; here it is relaxed to static equilibrium. The CoLI part model is coarsened to a
2 mm stiffness profile (bending and axial stiffness per segment, compliance-averaged). The same
profile is then solved by this simulator and by PyElastica under a frictionless tendon load. The disks
are about 80,000× stiffer in bending than the necks, which makes this a hard case for an explicit
dynamic code.

| Tendon force | This simulator (2 mm profile) | PyElastica (same profile) | Difference | Tip-position difference | This simulator, full 0.4 mm model |
|---|---|---|---|---|---|
| 2 N | 19.66° | 19.70° | −0.04° | 0.17 mm | 19.66° |
| 8 N | 78.66° | 78.49° | +0.17° | 0.31 mm | 78.64° |
| 15 N | 147.48° | 147.18° | +0.30° | 0.41 mm | 147.46° |

**Result.** The two codes agree to within **0.3° (≤ 0.2 %)** in tip angle and **0.41 mm** in tip
position on the 243 mm robot, up to 147° of bending. The coarse 2 mm profile matches the full 0.4 mm
part model to within 0.03°.

PyElastica's relaxation stopped at the 2,000,000-step cap. At that point its tip angle still changed by
only 0.002–0.004° per 10,000 steps, with changing sign. That residual is 10–100× smaller than the
differences above (see `drift_deg_per_10k_steps` in `validation/results_pyelastica.json`). The run takes
about 7 minutes.

**Implementation notes for PyElastica 1.0** (in the script):
- Use `stepper.step`; `do_step` is broken in 1.0.0.
- Use mass scaling plus kinetic damping (velocities zeroed at kinetic-energy peaks).
- Use rotational inertia ≥ S·dx/4. The shear coupling otherwise makes the explicit scheme unstable.
- Inflate the axial and shear stiffness ×100. PyElastica writes bending per *deformed* length (ε³
  scaling), which differs from curvature per undeformed length by about 3F/EA. A stiffer axis removes
  that formulation difference from the comparison.

**Unit checks.**
- On a uniform rod, PyElastica agrees with the exact discrete answer to 0.006 %.
- On a small two-material disk/neck rod, the two codes agree to 0.09 % (5.770° vs 5.775°).

---

## D. Material library vs datasheets

| Material | Datasheet | Library (`data/materials.toml`) | Comment |
|---|---|---|---|
| NinjaFlex 85A | E 12 MPa, UTS 26 MPa, elongation 660 % (NinjaTek) | `TPU_85A`: E0 12, UTS 26, elong 6.6 | match |
| Bambu TPU 95A HF | E 9.8 (XY) / 7.4 (Z) MPa, strength 27.3 / 22.3 MPa, elongation > 650 % ([TDS](https://www.additive-x.com/shop/mpattachments/file/viewonline/id/823/product_id/2584)) | `TPU_95A`: E0 26 (small-strain), secant 8.4 MPa at 100 %, UTS 35, kz_strength 0.75 | The TDS modulus is an ISO 527 secant value, consistent with the library curve. Z/XY strength is 0.82 in the TDS, so 0.75 is conservative. The library UTS is higher than the HF grade's; calibrate if strength governs. |
| Bambu PLA Basic | flexural modulus 2750 (XY) / 2370 (Z) MPa, flexural strength 76 / 68 MPa ([TDS](https://cdn.shopify.com/s/files/1/0380/5149/files/Bambu_PLA_Basic_Technical_Data_Sheet.pdf)) | `PLA`: E 3000 MPa | +9 %. PLA disks are about 100× stiffer than the TPU joints, so TDCR results do not change measurably. |

Interface bond strengths (TPU–PLA, TPU–PETG) are **placeholders**. Measure them with butt-joint coupons
(see [TEST_PROCEDURE.md](TEST_PROCEDURE.md)).

---

## E. Virtual slicer vs real slices

The print-settings study re-slices the part virtually for other wall, infill and pattern settings. It
was checked against real Bambu Studio slices of `examples/files/tdcr_tpu95.gcode.3mf`:

| Real slice | Bend angle difference | Material volume difference |
|---|---|---|
| grid 15 %, 2 walls | within 1–5 % | within 2–4 % |
| gyroid 30 %, 3 walls | within 1–5 % | within 2–4 % |
| zig-zag 15 %, 1 wall | within 1–5 % | +17 % |
| grid 40 %, 2 walls | within 1–5 % | within 2–4 % |
| cubic 20 %, 2 walls | within 1–5 % | within 2–4 % |

Use the study to rank variants, then confirm the chosen one with a real slice and a bend test.

## F. Calibration self-test

`test_data/examples/` contains synthetic bend-test data generated with a known stiffness factor (0.80)
and tendon friction (μ = 0.18):

```powershell
python calibrate.py bending --model examples/files/tdcr_tpu95.gcode.3mf --data test_data/examples/bend_tdcr_tpu95_example.csv --tag selftest --fit-friction
```

The fit recovers 0.795 and μ = 0.183.

---

## Known limitations (what is not validated)

Not yet compared with measurements:

- **Failure loads.** No published dataset with measured layer-separation or tearing loads of printed
  TDCRs was found. Calibrate them with `calibrate.py failure` once a print fails. Failure *locations*
  and the *ranking* of designs are more reliable than absolute failure loads.
- **Fatigue and creep.** The laws (Lake–Thomas crack growth, Basquin–Goodman, log-time creep) are
  standard forms, but their coefficients are placeholders. Only the calibration routines are checked
  (section A, synthetic data). Calibrate with your own cyclic and hold tests
  (see [TEST_PROCEDURE.md](TEST_PROCEDURE.md)).
- **Pneumatic actuators.** Only the pressure-cavity mechanics (A5) is verified. The pressure–angle
  response of a printed PneuNet has not been compared with measurements.
- **3-D and multi-segment robots.** The spatial solver is verified against exact and independent
  solutions (A8–A12), but no measured 3-D shapes of a printed multi-segment robot have been compared:
  the published printed robots tracked with motion capture do not release their data.

Outside the model (see also "Limits of the model" in the README):

- **Quasi-static.** No inertia, vibration or time response; tendon friction is modelled for pulling,
  not for releasing (no hysteresis). Recovery and Mullins softening are not modelled.
- **Beam-section theory.** Local 3-D effects use stress-concentration factors and Neuber's rule, not
  resolved FE stresses. Torsional stiffness of non-circular sections is approximate.
- **Contact.** After gaps close, the contact model is approximate. Self-contact is detected and reported
  as a limit, but not resolved, and there is no contact with other objects.
