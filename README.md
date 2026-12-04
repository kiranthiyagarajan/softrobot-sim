# SoftRobot Sim

**Design analysis for 3-D printed TPU continuum robots, both tendon-driven (TDCR) and pneumatic.**

Open your **sliced print file** and see how the robot will bend, where stress concentrates, and when it
will fail by layer-line separation, tearing, rupture or TPU↔PLA/PETG debonding. It also reports the
force or pressure needed for a bend angle, the maximum usable angle, how many actuation cycles it
survives and how far it creeps under a held load. It handles multi-segment robots bending in 3-D, maps
their workspace, and can work backwards from the behaviour you need to the geometry or print settings
that achieve it. It works for any TPU grade and for TPU + PLA/PETG multi-material prints. Measurements
from your own test prints calibrate the material models.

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
- **3-D and multi-segment robots:** spatial rod with torsion, 2–4 tendons per segment at any angle,
  segments that end part-way along the robot, antagonistic pretension, out-of-plane loads and payloads.
  **Workspace and payload maps** show every reachable tip position, how close each pose is to failing,
  and the tip stiffness with a payload.
- **Fatigue and creep:** cycles to failure for repeated actuation (crack growth from print defects for
  TPU, stress–life for PLA/PETG, bonds and anchors), and the extra bending after holding a load for
  10 s to 1 week (log-time creep). Both can be calibrated from a test print.
- **Inverse design:** give a target angle, maximum force, minimum stiffness, safety factor and fatigue
  life; it searches notch depth / pitch / width, disk pitch, backbone size and tendon offset (parametric
  designs) or infill pattern, infill % and wall count (sliced parts), and writes the best design.
- **Slicer integration:** a post-processing hook for OrcaSlicer, Bambu Studio and PrusaSlicer sends
  every sliced file to the app, which simulates it straight away (or watch an export folder).
- **Failure checks:** layer-line separation, tear growth, rupture, interlayer shear, multi-material
  debond, tendon cutting, anchor pull-through, and pneumatic wall/corner failure. Each comes with
  utilisation maps, stress concentrations (Kt from the measured profile) and the governing limit.
- **Calibration from test prints:** bend tests (stiffness and friction), tensile coupons (XY/Z),
  observed failures, bond coupons, creep hold tests and cycles to failure.
- **Tendon editor:** click the cross-section to place tendons (they follow the holes of a sliced part),
  drag where each segment is tied off, set forces and friction in a dialog. Multi-segment robots,
  from sliced files too, are simulated in 3-D. The same `[[tendon]]` tables can be written by hand.
- **Designs without CAD:** File → New design, then every value in a form (Settings tab).
- **Material packs:** share calibrated materials, bonds and manufacturing processes as one checked TOML
  file (File → Import / Export material pack, or `softrobot-sim packs`). Printed (`fdm`) and moulded
  (`cast`, isotropic) parts are both supported; an example cast-silicone pack is included.
- **Print-settings study:** compares infill patterns, infill % and wall loops without re-slicing.
- **Desktop-style UI** (dark theme): 3-D viewport, cross-section inspector, plots, Markdown reports,
  STL export.
- **Verified:** 38 analytic checks (13 of them for the 3-D solver), two published printed-robot
  datasets, and an independent rod code (see [Validation](#validation)).

## Install

### Download the app (no Python needed)

From the **[latest release](https://github.com/kiranthiyagarajan/softrobot-sim/releases/latest)**:

| System | Download | Install |
|---|---|---|
| **Windows 10/11** | `SoftRobotSim-…-Windows-Setup.exe` | Run it and click through. No administrator rights needed. Adds a Start-menu entry, a desktop shortcut and an uninstaller. (`…-Windows-Portable.exe` runs without installing.) |
| **macOS 11+**, Apple Silicon | `SoftRobotSim-…-macOS-arm64.dmg` | Open it and drag **SoftRobot Sim** to **Applications**. (Intel Macs: `…-macOS-x86_64.dmg` when available.) |
| **Linux** (Ubuntu 22.04+, Debian 12+, Fedora 36+ …) | `SoftRobotSim-…-Linux-x86_64.AppImage` | Make it executable (file properties → *Allow executing*, or `chmod +x`), then double-click it. It adds itself to the applications menu. |

Everything (Python, the solver libraries, the window) is inside the download, it works offline, and
it tells you in the status bar when a newer version is out.

**First launch only:** the downloads are not code-signed yet, so the system asks once:
- Windows: *"Windows protected your PC"* → **More info** → **Run anyway**.
- macOS: *"SoftRobot Sim can't be opened / Apple could not verify…"* → click **Done**, then
  **System Settings → Privacy & Security** → scroll down → **Open Anyway** (macOS 15+; on older
  versions right-click the app → **Open**).

Your results, uploads and calibrated materials are kept in `%LOCALAPPDATA%\SoftRobotSim` (Windows),
`~/Library/Application Support/SoftRobotSim` (macOS) or `~/.local/share/SoftRobotSim` (Linux), and
survive updates and uninstalling.

### Run from source (for development)

| | How | Start it |
|---|---|---|
| **Source checkout** (Python 3.12+) | `git clone https://github.com/kiranthiyagarajan/softrobot-sim.git`, then double-click **`setup.cmd`** (Windows) or run `sh setup.sh` (macOS/Linux) | the desktop / Start-menu shortcut, or `python app.py` |
| **pipx** (Python 3.11+, any OS) | `pipx install git+https://github.com/kiranthiyagarajan/softrobot-sim` (or `pipx install softrobot-sim` once it is on PyPI) | `softrobot-sim` |

The setup script makes a private environment in `.venv` with the exact package versions that were
tested (`requirements-lock.txt`), checks it, and adds the shortcuts; `python app.py`, `simulate.py`
etc. then always run with `.venv`. Neither way touches your system Python's packages. These versions
are tested on Windows, macOS and Linux for every change, with the oldest and newest supported versions.

Click **Notched TDCR** on the start screen, or drop your own `.gcode.3mf` onto the left panel.
`--browser` opens the app in your web browser instead of its own window.

**New to it?** The [tutorials](docs/TUTORIALS.md) take you from a first simulation (5 minutes) to your
own printed robot, multi-segment tendons and designs without CAD. The
[examples index](examples/README.md) says what each example file shows.

Command line (source checkout shown; the installed commands are `softrobot-simulate`,
`softrobot-design`, `softrobot-calibrate`, `softrobot-slicer-hook`, or `SoftRobotSim.exe simulate ...`):

```powershell
python simulate.py examples/files/tdcr_tpu95.gcode.3mf                        # report in results/tdcr_tpu95/
python simulate.py designs/tdcr3d_two_segment.toml --direction 30 --workspace   # 3-D robot + workspace map
python design_opt.py designs/tdcr_notched_tpu95.toml --target-angle 120 --max-force 15
```

Each `simulate.py` run writes `report.md` and `results.json` (key numbers for scripts) to `results/<name>/`.

Simulate every file you slice: add `softrobot-slicer-hook --launch` (or the source / exe command in
[docs/USER_GUIDE.md](docs/USER_GUIDE.md#13-slicer-integration)) as a post-processing script in OrcaSlicer,
Bambu Studio or PrusaSlicer.

## Validation

Every claim is reproducible from `validation/`. The full write-up, with sources and limitations, is in
**[docs/VALIDATION.md](docs/VALIDATION.md)**; the app shows the same results under **Help → Validation &
accuracy**.

| Check | Against | Result |
|---|---|---|
| Rod solver and sections (25 cases) | exact / independent solutions | all pass, max error 0.033 % |
| 3-D solver (13 cases): skew tendons, torsion, out-of-plane elastica, two segments, planar reduction | exact / independent solutions | all pass, max error 0.42 % |
| **CoLI** printed TDCR (TPU 95A + PLA), from its sliced file | measured, Tang & Xiao 2026 | joint stiffness 3.29 vs 3.2 N/mm (**+3 %**); disks touch at **30.5° vs 30°** |
| Printed NinjaFlex 85A cantilevers, large deflection | measured, Gallup et al. 2023 | tip-path error Z 0.007 / 0.020, between the authors' own FEA and beam models |
| Same CoLI stiffness profile, up to 147° bend | PyElastica (independent Cosserat code) | tip angle within 0.3° (≤ 0.2 %) |
| Virtual slicer | real Bambu Studio slices | bend angle within 1–5 % |
| Material library | Bambu / NinjaTek datasheets | consistent; interlayer strength factor conservative |

All of these used **uncalibrated** library materials. Not yet compared with measurements: failure
*loads* (none are published for printed TDCRs), fatigue and creep coefficients (placeholders), the
pressure–angle response of printed pneumatic actuators, and the measured 3-D shapes of printed
multi-segment robots (the 3-D solver itself is verified against exact solutions). Calibrate these with
your own prints; see [docs/VALIDATION.md](docs/VALIDATION.md#known-limitations-what-is-not-validated).

## Documentation

| Document | For |
|---|---|
| [docs/TUTORIALS.md](docs/TUTORIALS.md) | **start here**: step-by-step walk-throughs with the included examples |
| [docs/USER_GUIDE.md](docs/USER_GUIDE.md) | using the app and CLI, reading results, settings, preparing your CAD, workflows, troubleshooting |
| [docs/DESIGN_FILES.md](docs/DESIGN_FILES.md) | every key of design and settings files (for editing by hand, scripts or AI assistants) |
| [examples/README.md](examples/README.md) | what each example file shows and the command to run it |
| [docs/TEST_PROCEDURE.md](docs/TEST_PROCEDURE.md) | what to print and measure to calibrate the simulator for your printer |
| [docs/VALIDATION.md](docs/VALIDATION.md) | every verification claim, with numbers, sources and reproduce commands |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | how it works inside, the API, and how to extend it |
| [CONTRIBUTING.md](CONTRIBUTING.md) | development setup and checks before a pull request |

## Limits of the model

- Pneumatic actuators, and TDCRs without `[[tendon]]` tables, are simulated in their bending plane.
  Robots with `[[tendon]]` tables or `[[segments]]` (designs, sliced files and meshes) use the 3-D solver.
- Quasi-static: no inertia, vibration or time response. Tendon friction is modelled for pulling, not for
  releasing (no hysteresis).
- No contact forces between distant parts of the robot or with other objects: self-contact is detected
  and reported as a limit, but not resolved.
- Beam-section theory: local 3-D effects are handled with Kt and Neuber's rule, not resolved FE
  stresses. For a critical detail, a final FE check (FEBio, Abaqus) is still worthwhile.
- Time effects are corrections: creep (log-time law) and fatigue life are estimated,
  but recovery, hysteresis and Mullins softening are not modelled. The fatigue and creep coefficients
  are placeholders until calibrated with your prints.
- Torsional stiffness of non-circular sections is an approximation (exact for round sections).
- Contact after a gap closes is approximate.
- Library materials are typical values. Treat absolute failure loads as indicative until calibrated;
  trends and locations are reliable earlier.

## Repository layout

```
app.py                the desktop app (python app.py); front end in ui/, bundled libraries in ui/vendor/
simulate.py           run a file or design from the command line
design_opt.py         inverse design
calibrate.py          fit materials to test-print data
tools/                slicer post-processing hook
softrobot_sim/        readers (geometry/), voxel and part model, sections, planar and 3-D rod solvers,
                      failure, fatigue, creep, pneumatic, print study, inverse design, calibration,
                      reports, UI backend, CLI entry points (the root scripts are thin wrappers)
packaging/            PyInstaller spec and Windows build script; pyproject.toml builds the pip package
.github/workflows/    tests, wheel and .exe builds, releases
data/materials.toml   material and interface library (materials_user.toml = your calibrations, git-ignored)
designs/              parametric example designs (planar, 3-D with [[segments]] or individual [[tendon]] tables)
examples/files/       sample sliced 3MF (TPU 95A), STLs (incl. a tapered two-segment robot), 2-part 3MF
                      (TPU 85A + PLA), CoLI sliced for the H2D; examples/README.md says what each shows
examples/packs/       example material pack (cast silicones)
tests/                tendons, tendon editor, solver regressions, material packs and robot-type registry
test_data/            CSV templates and synthetic example data
validation/           verification and validation scripts and their results
docs/                 documentation
```

## Credits and license

- MIT licensed, see [LICENSE](LICENSE). Third-party files and their licences are listed in
  [THIRD_PARTY.md](THIRD_PARTY.md).
- The CoLI model in `examples/files/coli_tdcr_h2d.*` is © Tang & Xiao, Apache-2.0
  ([github.com/TangRobot/CoLI](https://github.com/TangRobot/CoLI)); see `validation/coli/SOURCE.md`.
- The cantilever data was digitised from Gallup et al., *Polymers* 2023 (CC BY 4.0).

If you use SoftRobot Sim in research, please cite it (GitHub's **Cite this repository** button uses
[CITATION.cff](CITATION.cff)) and the validation sources you rely on.
