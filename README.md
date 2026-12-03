# SoftRobot Sim

**Design analysis for 3-D printed TPU continuum robots, both tendon-driven (TDCR) and pneumatic.**

Open your **sliced print file** and see how the robot will bend, where stress concentrates, and when it
will fail by layer-line separation, tearing, rupture or TPU↔PLA/PETG debonding. It also reports the
force or pressure needed for a bend angle and the maximum usable angle. It works for any TPU grade and
for TPU + PLA/PETG multi-material prints. Measurements from your own test prints calibrate the material
models.

![SoftRobot Sim showing a notched TPU 95A TDCR bending under tendon load](docs/img/ui_tdcr.jpg)

## Why a sliced file?

A printed robot is not its CAD model. Walls, sparse infill, bead widths, which extruder prints where, and
the layer direction all change stiffness and strength, and layer lines are where printed TPU fails
first. SoftRobot Sim reads the toolpaths from Bambu Studio, OrcaSlicer, PrusaSlicer or Cura and
simulates the part **as printed**.

## Features

- **Inputs:** sliced `.gcode.3mf` / `.gcode` (recommended), `.3mf` projects, `.stl`, `.obj`, `.step`
  (via gmsh), and parametric design files.
- **Mechanics:** large-deflection Cosserat rod with nonlinear multi-material fibre sections.
  - Hyperelastic TPU and elastoplastic PLA/PETG.
  - Tendon loads with capstan friction, chamber pressure, tip loads and gravity.
  - Notch, disk and PneuNet gap closure.
- **Failure checks:** layer-line separation, tear growth, rupture, interlayer shear, multi-material
  debond, tendon cutting, anchor pull-through, and pneumatic wall/corner failure. Each comes with
  utilisation maps, stress concentrations (Kt from the measured profile) and the governing limit.
- **Calibration from test prints:** bend tests (stiffness and friction), tensile coupons (XY/Z),
  observed failures and bond coupons.
- **Print-settings study:** compares infill patterns, infill % and wall loops without re-slicing.
- **Desktop-style UI** (dark theme): 3-D viewport, cross-section inspector, plots, Markdown reports,
  STL export.
- **Verified:** 25 analytic checks, two published printed-robot datasets, and an independent rod code
  (see [Validation](#validation)).

## Quick start

Requires Python 3.11+.

```powershell
git clone https://github.com/kiranthiyagarajan/softrobot-sim.git
cd softrobot-sim
python -m pip install -r requirements.txt
python app.py
```

Your browser opens `http://localhost:8765`. Click **Notched TDCR** on the start screen, or drop your own
`.gcode.3mf` onto the left panel. Command-line use:

```powershell
python simulate.py examples/files/tdcr_tpu95.gcode.3mf     # writes results/tdcr_tpu95/report.md
```

## Validation

Every claim is reproducible from `validation/`. The full write-up, with sources and limitations, is in
**[docs/VALIDATION.md](docs/VALIDATION.md)**; the app shows the same results under **Help → Validation &
accuracy**.

| Check | Against | Result |
|---|---|---|
| Rod solver and sections (25 cases) | exact / independent solutions | all pass, max error 0.033 % |
| **CoLI** printed TDCR (TPU 95A + PLA), from its sliced file | measured, Tang & Xiao 2026 | joint stiffness 3.29 vs 3.2 N/mm (**+3 %**); disks touch at **30.5° vs 30°** |
| Printed NinjaFlex 85A cantilevers, large deflection | measured, Gallup et al. 2023 | tip-path error Z 0.007 / 0.020, between the authors' own FEA and beam models |
| Same CoLI stiffness profile, up to 147° bend | PyElastica (independent Cosserat code) | tip angle within 0.3° (≤ 0.2 %) |
| Virtual slicer | real Bambu Studio slices | bend angle within 1–5 % |
| Material library | Bambu / NinjaTek datasheets | consistent; interlayer strength factor conservative |

All of these used **uncalibrated** library materials. Failure *loads* have not been validated against
measured failures (none are published for printed TDCRs), so calibrate them with your own prints.

## Documentation

| Document | For |
|---|---|
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | using the app and CLI, reading results, settings, workflows, troubleshooting |
| [docs/TEST_PROCEDURE.md](docs/TEST_PROCEDURE.md) | what to print and measure to calibrate the simulator for your printer |
| [docs/VALIDATION.md](docs/VALIDATION.md) | every verification claim, with numbers, sources and reproduce commands |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | how it works inside, the API, and how to extend it |
| [CONTRIBUTING.md](CONTRIBUTING.md) | development setup and checks before a pull request |

## Limits of the model

- Planar bending in one plane: no torsion or out-of-plane loads.
- Beam-section theory: local 3-D effects are handled with Kt and Neuber's rule, not resolved FE
  stresses. For a critical detail, a final FE check (FEBio, Abaqus) is still worthwhile.
- Quasi-static: no viscoelastic creep, hysteresis or fatigue.
- Contact after a gap closes is approximate.
- Library materials are typical values. Treat absolute failure loads as indicative until calibrated;
  trends and locations are reliable earlier.

## Repository layout

```
app.py                desktop-style UI server (python app.py); front end in ui/
simulate.py           run a file or design from the command line
calibrate.py          fit materials to test-print data
softrobot_sim/        readers (geometry/), voxel and part model, sections, rod solver,
                      failure, pneumatic, print study, calibration, reports, UI backend
data/materials.toml   material and interface library (materials_user.toml = your calibrations, git-ignored)
designs/              parametric example designs
examples/files/       sample sliced 3MF (TPU 95A), STL, 2-part 3MF (TPU 85A + PLA), CoLI sliced for the H2D
test_data/            CSV templates and synthetic example data
validation/           verification and validation scripts and their results
docs/                 documentation
```

## Credits and license

- MIT licensed, see [LICENSE](LICENSE).
- The CoLI model in `examples/files/coli_tdcr_h2d.*` is © Tang & Xiao, Apache-2.0
  ([github.com/TangRobot/CoLI](https://github.com/TangRobot/CoLI)); see `validation/coli/SOURCE.md`.
- The cantilever data was digitised from Gallup et al., *Polymers* 2023 (CC BY 4.0).

If you use SoftRobot Sim in research, please cite this repository and the validation sources you rely on.
