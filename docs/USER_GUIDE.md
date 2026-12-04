# User guide

SoftRobot Sim predicts how a 3-D printed **tendon-driven continuum robot (TDCR)** or **pneumatic bending
actuator** bends under load, where stress concentrates, and when it fails by layer-line separation,
tearing, rupture or TPU↔PLA/PETG debonding. It also estimates fatigue life and creep, simulates
multi-segment robots bending in 3-D, and can search for the geometry or print settings that meet a
target. It works for any TPU grade and for TPU + PLA/PETG multi-material prints.

**New here?** Follow the [tutorials](TUTORIALS.md) first (your first simulation in 5 minutes, then
your own robot, multi-segment tendons and designs without CAD). This guide explains every part in
detail; the [design file reference](DESIGN_FILES.md) lists every setting, and the
[examples index](../examples/README.md) says what each example file shows.

- [1. Install and start](#1-install-and-start)
- [2. Choosing an input file](#2-choosing-an-input-file)
  - [Preparing your robot for the simulator](#preparing-your-robot-for-the-simulator)
- [3. The window](#3-the-window)
- [4. Reading the results](#4-reading-the-results)
- [5. Settings for your part](#5-settings-for-your-part)
- [6. Calibrating with test prints](#6-calibrating-with-test-prints)
  - [Material packs and manufacturing processes](#material-packs-and-manufacturing-processes)
- [7. Print-settings study (no re-slicing)](#7-print-settings-study-no-re-slicing)
- [8. Tendons: where they run and where they are tied off](#8-tendons-where-they-run-and-where-they-are-tied-off)
- [9. Designs without CAD](#9-designs-without-cad)
- [10. 3-D and multi-segment robots](#10-3-d-and-multi-segment-robots)
- [11. Fatigue life and creep](#11-fatigue-life-and-creep)
- [12. Inverse design](#12-inverse-design)
- [13. Slicer integration](#slicer-integration)
- [14. Command line](#14-command-line)
- [15. Typical workflows](#15-typical-workflows)
- [16. Troubleshooting](#16-troubleshooting)

---

## 1. Install and start

**Most people: download the app** from the [latest release](https://github.com/kiranthiyagarajan/softrobot-sim/releases/latest). Nothing else is needed:

| System | File | Install | First launch |
|---|---|---|---|
| Windows 10/11 (64-bit) | `…-Windows-Setup.exe` | run it; per-user, no admin rights; Start menu, desktop shortcut, uninstaller in *Installed apps* | *Windows protected your PC* → **More info** → **Run anyway** (once) |
| Windows, no install | `…-Windows-Portable.exe` | none; run it from anywhere (a USB stick works) | same as above |
| macOS 11+ (Apple Silicon; Intel build when available) | `…-macOS-arm64.dmg` | open, drag **SoftRobot Sim** to **Applications** | after the warning: **System Settings → Privacy & Security → Open Anyway** (once) |
| Linux x86-64, glibc 2.35+ | `…-Linux-x86_64.AppImage` | `chmod +x` (or *Allow executing* in file properties), double-click | adds itself to the applications menu |

The first-launch prompts appear because the downloads are not code-signed (that needs paid
certificates); they appear once per download. The app checks GitHub for a newer release when it
starts (an anonymous request) and shows *Update available* in the status bar; nothing is downloaded
automatically. `SOFTROBOT_SIM_NO_UPDATE_CHECK=1` turns that off. Uninstalling keeps your workspace.
On Linux the window uses the bundled Qt WebEngine; if it cannot start (very minimal systems), the app
opens in your web browser instead.

For development, or to use the command-line tools from Python, the other ways below run the same
program. None of them install anything into your system Python:

| | Install | Start | Command line |
|---|---|---|---|
| Windows exe | download `SoftRobotSim.exe` from the GitHub Releases page (nothing else needed) | double-click; `SoftRobotSim.exe shortcut` adds desktop / Start-menu shortcuts | `SoftRobotSim.exe simulate …`, `… design …`, `… calibrate …`, `… hook …` |
| source (Python 3.12+) | `git clone https://github.com/kiranthiyagarajan/softrobot-sim.git`, then **`setup.cmd`** (Windows, double-click) or `sh setup.sh` (macOS/Linux) | desktop / Start-menu shortcut, or `python app.py` | `python simulate.py`, `design_opt.py`, `calibrate.py`, `tools/slicer_postprocess.py` |
| pipx (Python 3.11+) | `pipx install git+https://github.com/kiranthiyagarajan/softrobot-sim` (`pipx install softrobot-sim` once on PyPI) | `softrobot-sim` | `softrobot-simulate`, `softrobot-design`, `softrobot-calibrate`, `softrobot-slicer-hook` |

`python -m softrobot_sim <command>` also works everywhere.

**Dependencies.** The packages the simulator needs (numpy, scipy, matplotlib, Pillow, pywebview) are
kept apart from the rest of your computer:

- `setup.cmd` / `setup.ps1` / `setup.sh` create `.venv` in the checkout and install
  `requirements-lock.txt`, the exact versions that were tested. Run it again any time (it brings `.venv`
  back to the lock file); `setup.ps1 -Recreate` / `sh setup.sh --recreate` rebuilds it, e.g. after
  moving the folder or installing a new Python. The root scripts (`app.py`, `simulate.py`, …) re-run
  themselves with `.venv`'s Python when `.venv` exists, so typing `python app.py` with any Python uses
  the tested versions (set `SOFTROBOT_SIM_NO_VENV=1` to turn that off).
- pipx gives an installed copy its own environment. Plain `pip install` also works inside a venv you
  manage yourself (`pip install -c requirements-lock.txt ...` pins the tested versions).
- `requirements.txt` / `pyproject.toml` hold the supported ranges (numpy ≥ 2.1, scipy ≥ 1.14,
  matplotlib ≥ 3.9, Pillow ≥ 10, pywebview ≥ 6; Python ≥ 3.11). GitHub Actions tests the locked set on
  Windows, macOS and Linux, the oldest versions (`requirements-min.txt`) on Python 3.11, and the newest
  releases on Python 3.13/3.14, for every change.

**Where files go.** In a source checkout everything stays in the repository folder. The exe and the pip
package keep your results, uploads, calibrated materials and editable copies of the example designs
in a workspace folder: `%LOCALAPPDATA%\SoftRobotSim` on Windows, `~/.local/share/SoftRobotSim`
elsewhere (set `SOFTROBOT_SIM_HOME` to choose another). `softrobot-sim paths` (or
`SoftRobotSim.exe paths`) prints both locations. Command-line paths such as
`designs/tdcr_notched_tpu95.toml` are looked up in the workspace when they don't exist in the current
folder. The pip package leaves out the 26 MB CoLI example; download it from the repository if you need it.

**Building them yourself.** Each script builds in its own environment `build/venv` (lock file +
PyInstaller) and smoke-tests the result: `packaging\build_windows.ps1` (installer with Inno Setup 6 if
installed, plus the portable exe), `packaging/build_macos.sh` (`.dmg`, on a Mac), and
`packaging/build_linux.sh` (AppImage, on Linux; build on the oldest distribution you want to support). `python -m build` makes the wheel
and sdist from `pyproject.toml`. The GitHub workflow `.github/workflows/build.yml` does both for every
push; for a tag `v*` (`git tag v0.3.0`, `git push --tags`) it attaches the exe and the wheel to a GitHub
release. Publishing to PyPI is off until you set it up once: add a "trusted publisher" on pypi.org
(project `softrobot-sim`, this repository, workflow `build.yml`, environment `pypi`), then set the
repository variable `PUBLISH_PYPI` to `true` (GitHub → Settings → Secrets and variables → Actions →
Variables).

**It is a desktop app.** It opens in its own window (with its own taskbar icon); close the window to
quit. No internet connection is needed: Three.js, Chart.js and the fonts are bundled in `ui/vendor/`.
The window uses the Edge WebView2 runtime that is part of Windows 10 and 11 (WebKit on macOS, GTK or
Qt on Linux) through the `pywebview` package.

**Shortcuts.** *Help → Add to desktop & Start menu*, or `python -m softrobot_sim shortcut`
(`SoftRobotSim.exe shortcut`), adds a "SoftRobot Sim" shortcut to the desktop and the Start menu. It
starts the app without a console window. `… shortcut --remove` takes them away again. With a source
checkout the shortcut points at this checkout and the Python that created it, so run it again if you
move the folder or change Python.

**Options.** `--browser` opens the app in your web browser instead of a window (`http://localhost:8765`),
`--no-browser` runs only the local server, `--port 9000` uses another port. If the app is already
running, starting it again with `--open FILE` hands the file to the open window. Without a console
(shortcut, exe), messages go to `app.log` in the workspace. Inside, the app is still a small local
server on 127.0.0.1 (never reachable from other computers), so the slicer hook and `--watch` can reach it.

## 2. Choosing an input file

The best input is the **sliced file**. The model then uses what the printer will actually lay down: real
bead widths, perimeters vs infill, infill porosity, which extruder prints where, and the layer direction.

| Input | What the model gets |
|---|---|
| `.gcode.3mf` (Bambu Studio / OrcaSlicer: *File → Export → Export sliced file*) | toolpaths, slicer settings and filament per extruder (**recommended**) |
| `.gcode` (Bambu, Orca, PrusaSlicer, Cura) | toolpaths and settings. For PrusaSlicer, switch off binary G-code. |
| `.3mf` project (unsliced, multi-part) | geometry and the extruder per part, assumed 100 % solid |
| `.stl` / `.obj` | geometry only, assumed 100 % solid; file Z = build direction |
| `.step` | needs `pip install gmsh`. It is easier to open the STEP in your slicer and export the sliced file. |
| `designs/*.toml` | parametric designs for fast exploration (seconds instead of minutes) |

The first time a file is opened, a settings file `<file>.toml` is written next to it. The simulator
guesses the robot type, axis, materials and load range, and you can correct them in the **Settings**
tab (see 5).

Voxelising a large sliced file takes from about 30 s up to a few minutes (the 25 MB CoLI example takes
about 2 minutes). The result is cached for the session.

### Preparing your robot for the simulator

The simulator reads the robot's cross-sections slice by slice along its axis, finds holes, gaps and
materials, and builds a rod model from them. A few habits make that reliable:

| Feature | Do | Why |
|---|---|---|
| **Shape** | Model the robot **straight**, along one axis, clamped at one end. | The longest dimension is taken as the axis (or set `axis` and `base`). |
| **Clamp** | Keep a solid block at the base and set `clamp_length` to the length your clamp holds. | The clamped part is not simulated. |
| **Tendon holes** | Closed holes, **smaller than 15 mm²** (e.g. Ø1–2 mm), **≥ 0.4 mm off the centre line**, starting in the first quarter of the length. A hole may end part-way: the tendon is then tied off there. | Larger holes count as a bore (`lumen_max_area`); holes at the centre cannot bend the robot. |
| **Walls around holes** | At least 2 extrusion widths (≈ 0.8 mm) between a hole and the surface. | Thinner walls get a warning: they tear or leak. |
| **Notches, disk gaps** | Open to one side (a recess, not an internal void), with a root radius rather than a sharp corner. | The simulator needs to see the gap close; the root radius sets Kt. |
| **Two materials** | Separate bodies, one extruder each (TPU backbone, PLA disks), and set `[materials]` per extruder. | Each material gets its own model; bond failure is checked at the boundary. |
| **Tapers, spirals, varying sections** | Fine as they are: every slice gets its own section, and tendons follow their holes. | See `examples/files/tdcr_tapered_2seg.stl`. |
| **Pneumatic** | Closed chambers joined by a channel; a strain-limiting layer as its own body. | Chambers must be off-centre to bend (or set `bend_direction`). |
| **Several objects on a plate** | Keep one robot per plate, or name it with `object`. | Only one robot is simulated. |

Export the **sliced** file if you can (walls, infill and bead widths change stiffness and strength).
An STL is fine for a first look; it is treated as 100 % solid. Scripts can generate the geometry
directly: `examples/make_tapered_tdcr.py` writes a printable STL with only numpy and scipy.

## 3. The window

![SoftRobot Sim](img/ui_tdcr.jpg)

| Area | What it does |
|---|---|
| **Top bar** | Menus. *Max load* and *Steps* set the load sweep (N for tendons, kPa for pressure). **Simulate** reruns it. |
| **Resource Browser** (left) | Example parts, your uploads and parametric designs. Click one to load it, or drop a file on the panel. The **Material Library** below lists all materials, including your calibrated ones. |
| **3-D viewport** | The deformed robot, with every printed cross-section drawn to scale. It also shows the tendon or chambers, the clamp and the undeformed outline. Colour by *utilisation* (failure risk), *axial strain*, *governing failure mode* or *material*. The ▶ button and timeline play the load sweep, and the overlay shows the load, tip angle and maximum utilisation. |
| **Entity Tree** (right, top) | Features found in the part: notches, disks, chambers, lumens and the clamp. A dot shows each feature's risk; click a feature to inspect it. |
| **Component Inspector** (right) | Limits and key numbers (max usable angle, load needed, stiffness) and the model's details and warnings. Click the robot to see that slice's cross-section: stress/strain map, neutral axis, forces and the utilisation of every failure mode. |
| **Settings** (right tab) | Robot type, clamp length, materials per extruder, load range and friction. **Apply & re-simulate** saves them. The raw TOML can also be edited there. |
| **Bottom dock** | *Plotting*: angle vs load with limit lines, utilisation vs load, utilisation along the robot. *Console*: log. *Test-print data*: calibration (see 6). *Print-settings study* (see 7). |
| **Help menu** | Getting started, **Validation & accuracy** (every verification result), keyboard shortcuts, this guide. |
| **Progress** | While something runs, a card over the viewport shows a progress bar with the percentage, what is happening now (for example *Load step 12 of 25* or *Voxelising layer 140 of 400*), the time so far and an estimate of the time left. A bar that moves back and forth means the length of that step is not known (fitting a calibration, drawing the report). The status bar shows the same bar, also for shorter requests. |

**Mouse:** left-drag to orbit, right-drag to pan, wheel to zoom, click to inspect a slice.
**Keys:** `Space` play/pause · `←/→` step · `Home` first step · `L` jump to the governing limit ·
`1/2/3` front/side/top view · `R` reset camera · `Ctrl+Enter` simulate · `Ctrl+O` open a file · `F5`
reload · `?` shortcuts · `Esc` close/clear.

**File menu:** *Write report* writes a Markdown report with figures to `results/<part>/` and opens it.
*Export STL per material* writes one STL per material.

## 4. Reading the results

- **Utilisation = demand / capacity.** A value of 1.0 means failure is predicted; red in the viewport
  means utilisation is close to 1 or above.
- **Governing limit.** The first of these sets the robot's **max usable angle** and the **load
  needed** for it:
  - a failure mode reaching 1.0;
  - **gap closure** (notches or disks touch, a geometric limit);
  - **self-contact** (the robot curls round onto itself, or its disks hit each other). The model has
    no contact forces between distant parts of the robot, so results beyond this point are not
    physical;
  - the end of the load range.

  Press `L` to jump to that limit.
- **Failure modes:**

  | Mode | Meaning |
  |---|---|
  | Layer-line separation | tension across the layers exceeds the interlayer strength. This is usually the weakest mode of a printed part. |
  | Tear growth | a crack grows from a notch root or weld-line defect (tearing energy). |
  | Bulk rupture | the filament itself breaks along the extrusion direction. |
  | Interlayer shear | shear along the layer planes. |
  | Multi-material debond | tension across a TPU↔PLA/PETG boundary. |
  | Tendon cutting guide | contact pressure of the tendon on the lumen exit (wear / cut-through). |
  | Pneumatic chamber modes | wall ballooning, wall rupture, wall and corner layer separation. |
- **Stress concentrations** at notch roots and shoulders use a Kt computed from the measured profile
  (Neuber). Click a notch to see its value.
- **Warnings** in the Inspector point out things that can invalidate a result, for example a wall
  between the tendon lumen and the surface that is too thin, or a gap that may not close.

**How much to trust it.** The model was compared against published measurements and independent solvers
(**Help → Validation & accuracy**, and [VALIDATION.md](VALIDATION.md)). With uncalibrated library
materials, stiffness and bend angles came within about 3–10 % of measured printed parts. Failure loads are
indicative until calibrated; failure *locations* and design rankings are more reliable.

## 5. Settings for your part

Each input file has a `<file>.toml` next to it (designs are their own TOML). The important keys are:

```toml
[part]
type = "tdcr"              # "tdcr" or "pneumatic"
process = "fdm"            # "fdm" (printed) or "cast" (moulded, isotropic); packs can add more
axis = "auto"              # robot axis: auto (longest), x, y, z
base = "min"               # clamped end: min or max along the axis
clamp_length = 5.0         # mm of the base held by the clamp
print_orientation = "auto" # how it was printed relative to the robot (sets the layer direction)

[materials]                # one entry per extruder / filament slot
1 = "TPU_95A"              # or a calibrated "TPU_95A@myprinter", or any "TPU_92A" (interpolated)
2 = "PLA"

[tendons]
max_force = 30.0           # N, end of the load sweep
friction_mu = 0.1          # capstan friction along the lumen
tip_anchor_thickness = 2.0

[pneumatic]
max_pressure_kPa = 100.0

[loads]
steps = 25
gravity = false
tip_force = [0.0, 0.0]     # N, extra payload at the tip
```

Edit these in the UI's **Settings** tab, or in any text editor followed by **File → Reload** (`F5`).
Every key, with its default, is listed in the [design file reference](DESIGN_FILES.md).

## 6. Calibrating with test prints

The bottom dock's **Test-print data** tab offers six calibrations: bend test, tensile coupon, observed
failure, bond test, creep hold test and fatigue (cycles to failure). Each saves a calibrated material
`name@tag` in `data/materials_user.toml` (in the workspace folder for the exe / pip); select it in
Settings → materials. Click **Example data** to see the format.

The step-by-step procedure (what to print, how to clamp, how to measure the angle, which test matters
most) is in **[TEST_PROCEDURE.md](TEST_PROCEDURE.md)**. In short: **one bend test of your robot** is the
most valuable test, because it fits stiffness and tendon friction together.

### Material packs and manufacturing processes

A **material pack** is a small TOML file of materials, multi-material bonds and manufacturing
processes, so one lab's calibrated filaments (or a set of casting silicones) can be shared and
installed in one step. Packs are data only: they contain numbers, never code.

- **Install:** File → **Import material pack…**, or the ◆ button in the Material Library title, then
  pick a `.toml`. The pack is checked first; errors (a missing stiffness, a negative strength, a
  `based_on` that does not exist) refuse it with a report, warnings (an unusual value, a name that
  overrides a built-in material) are shown but it installs. Pack materials get a ◆ marker.
- **Share your calibrations:** File → **Export material pack…**, tick the materials (your calibrations
  are ticked already) and give the pack a name. The file is written in full, so it works on an
  installation that does not have your calibrations.
- **Remove:** File → **Material packs…** → Remove (click twice).
- **Try it:** the Material packs window has **Install example: cast silicones** (Ecoflex 00-30 and
  Dragon Skin 10, nominal datasheet values; calibrate before trusting them).

Load order: built-in library → packs (in file-name order) → your own calibrations, so a calibration
always wins. Packs live in `data/packs/` in the workspace folder.

A pack file looks like this:

```toml
[pack]
name = "Lab TPU"
description = "X1C, 0.4 mm nozzle, 230 C"
author = "Soft robotics lab"
version = "2"
format = 1

[material."TPU_95A@lab"]
based_on = "TPU_95A"        # start from an existing material (built-in, earlier pack or this pack)
E0 = 31.0                   # then change only what you measured
kz_strength = 0.62

[interface."TPU_95A@lab-PLA"]
bond_strength = 3.1         # MPa, bond between two materials (or families)

[process.sls]               # a manufacturing process (optional)
label = "SLS powder bed"
layered = true
scale = { kz_strength = 1.2 }
set = { layer_Kt = 1.1 }
```

The **manufacturing process** says how the part was made. `fdm` (the default) applies each
material's interlayer factors; `cast` treats the part as moulded, with no layers, so it is isotropic.
Choose it with `process = "cast"` at the top of a design file, or Settings → Part → **process** for a
sliced file or mesh. The window shows it as **Made by**.

From the command line:

```bash
softrobot-sim packs list
softrobot-sim packs check lab_tpu.toml       # check only
softrobot-sim packs import lab_tpu.toml
softrobot-sim packs export -o lab_tpu.toml --name "Lab TPU" "TPU_95A@lab"
softrobot-sim packs remove "Lab TPU"
softrobot-sim packs types                    # robot types and processes
```

## 7. Print-settings study (no re-slicing)

Bottom dock → **Print-settings study**:

1. Tick infill patterns (grid, rectilinear/zig-zag, aligned rectilinear, triangles, honeycomb,
   gyroid, cubic, concentric).
2. List infill densities (for example `10, 20, 40`) and wall-loop counts (`1, 2, 3`).
3. Set the load range and a target bend angle, then click **Run study**.

Every combination is re-sliced *virtually* from the part's shape. Perimeters, top/bottom shells and the
infill pattern are rebuilt using the layer height and line widths from the opened file. Each variant
takes 2–3 s.

The table compares the max usable angle and what limits it, the load needed for the target angle, tip
stiffness and material used. The chart shows all bend curves, or the trade-off between force and max
angle. **Double-click** a row to open that variant in 3-D. The row also shows the exact slicer settings
to print it.

Checked against real Bambu Studio slices, bend angles agree within 1–5 %. Use the study to **rank**
variants, then confirm the chosen one with a real slice and ideally a bend test.

## 8. Tendons: where they run and where they are tied off

Everything here can be done in the app or written in the TOML file. Both write and read the same
`[[tendon]]` tables, so you, a script or an AI assistant can use whichever is easier.

**In the app: Simulation → Tendons…** (or *Tendon editor…* in the Settings tab):

1. **Click the cross-section** to add a tendon. On a sliced file or mesh it snaps to a detected hole and
   then follows that hole along the robot (holes are numbered; holes that stop early are still found).
   Elsewhere it keeps the position you clicked. Drag a tendon to move it; click it to edit it.
2. A **dialog** asks for the rest: its name, where it is **tied off** (the tip, or a distance from the
   clamped base), its largest pull (*max force*) and, under *More parameters*, friction, pretension,
   knot diameter and the material thickness under the knot. Leave a field blank to use the default
   shown (the defaults for all tendons are in the editor too).
3. Tendons tied off at the same place form a **segment**; the **length bar** under the cross-section
   shows them in colour. Drag a segment's marker along the bar to move where all its tendons are tied
   off. Click the bar to see the cross-section somewhere else.
4. **Add a segment (equally spaced)…** places 2–12 tendons around the axis in one go (on a sliced part
   each goes into the nearest free hole). **A tendon in every hole** adds one per detected hole.
5. **Save & re-simulate**. With tendons defined, the robot is simulated in 3-D: the toolbar gets
   *Direction*, *Segment* and *Payload*, and the workspace map works (section 10).

On a sliced part, **Back to automatic tendon** removes the list again (planar model, the hole farthest
from the centre is pulled). Positions on a sliced part are measured from the robot's centre line in
the part's slice plane, so they match the X/Y of your CAD for a robot printed upright.

A step-by-step walk-through is [tutorial 3](TUTORIALS.md#3-a-multi-segment-robot-with-the-tendon-editor);
`examples/files/tdcr_tapered_2seg.stl` (six tendons in holes, two segments) and
`designs/tdcr3d_custom_tendons.toml` are ready-made examples.

**In the file** (`<part>.toml` next to a sliced file, or the design file):

```toml
[[tendon]]
name = "proximal"
hole = 1                   # sliced file / mesh: follow detected hole 1
anchor = 60.0              # mm from the base; "tip" or left out = the free end (or where its hole ends)
max_force = 15.0           # N

[[tendon]]
name = "distal"
angle_deg = 180.0          # or a fixed position: angle (part: from X toward Y; design: from +y toward +z)
radius = 6.0               # mm from the centre line
friction_mu = 0.15         # optional per tendon: friction_mu, pretension, knot_diameter, anchor_thickness
```

Defaults for every tendon come from `[tendons]` (`max_force` for parts, `[loads] max_tendon_force` for
designs, `friction_mu`, `pretension`, `knot_diameter`, `tip_anchor_thickness`). Each tendon's anchor
gets its own pull-through check. The file is checked when it is loaded: an unknown key, a hole number
that does not exist or an anchor beyond the tip is reported with the tendon's name. All keys are in
the [design file reference](DESIGN_FILES.md#tendon-individual-tendons-3-d).

## 9. Designs without CAD

**File → New design (no CAD)…** starts a design file from one of the examples (notched or disk TDCR,
two-segment 3-D TDCR, PneuNet) in your uploads folder. The **Settings** tab then shows every design
value as a form: geometry and layout, backbone shape, notches or disks, materials, print settings and
loads. Only the fields that apply are shown; for example, choosing *disks* shows the disk fields with
sensible starting values. *Apply & re-simulate* writes only what you changed into the file, keeping
its comments. The raw TOML stays available underneath. Every key is explained in the
[design file reference](DESIGN_FILES.md).

## 10. 3-D and multi-segment robots

Parametric designs with `type = "tdcr3d"` (or a `tdcr` design with `[[segments]]` or `[[tendon]]`
tables), and sliced files or meshes with `[[tendon]]` tables, use the spatial rod solver: bending in
any direction, torsion, out-of-plane loads, and several segments with their own tendons. Example:
`designs/tdcr3d_two_segment.toml`. `[[segments]]` is a shorthand for equally spaced tendons; the tendon
editor turns it into individual `[[tendon]]` tables when it saves.

```toml
type = "tdcr3d"
[geometry]
layout = "disks"            # uniform | disks (notches only open in one plane)
[tendons]
pretension = 0.5            # N on every tendon (antagonistic co-contraction)
friction_mu = 0.1
[[segments]]                # base segment: its tendons end at s = 80 mm
length = 80.0
tendons = 3                 # 2 = antagonistic pair (planar), 3 or 4 = any direction
radius = 9.5                # tendon offset from the axis [mm]
phase_deg = 0.0             # angle of the first tendon (0 = +y, 90 = +z)
max_force = 15.0
[[segments]]                # second segment: tendons run through segment 1 and end at s = 140 mm
length = 60.0
tendons = 3
radius = 9.5
phase_deg = 60.0
max_force = 10.0
[loads]
payload_g = 20.0            # used by the workspace payload map
```

A bend **direction** ψ is turned into tendon forces with a non-negative least-squares split over the
segment's tendons (each tendon pulls only). In the app, a 3-D model adds **Direction**, **Segment** and
**Payload** fields next to *Max load*. The viewport shows the full 3-D shape and every tendon (one
colour per segment). Clicking a slice shows its cross-section rotated to the local bending axis.

**Workspace & payload map** (Simulation menu): random directions and forces for every segment, plus the
extreme poses, are simulated. Each tip position is coloured by its maximum utilisation (red ring =
failure). With a payload, each pose is solved again with the payload hanging along −Y to give the tip
deflection and stiffness. Poses where the payload pulls along the robot's axis are left out of the
stiffness statistics. Each pose takes about 1 s, or 2 s with a payload. The figure and the raw data go
to `results/<design>/workspace.png/.json`.

Failure checks in 3-D: each section is checked for bending about its own resultant axis. Flat-printed
parts turn the layer normal with it. The torsional shear stress is added to the interlayer-shear check.
The torsional stiffness is GJ = G·min(I_p, A⁴/(4π² I_p)), exact for round sections and an estimate for
others.

## 11. Fatigue life and creep

**Fatigue.** Every sweep also reports how many cycles of 0 → load → 0 the robot survives (status bar
*Fatigue life*, Inspector *Limits & key numbers*, the selected section, and the CLI line
`Fatigue life of 0 -> … cycles`).
- **TPU:** a crack grows from the print defect (in-plane surface defect, or the weld line between
  layers) by the Lake–Thomas law. The life is integrated in closed form up to the static tearing limit.
- **PLA/PETG, multi-material bonds and tendon anchors:** stress–life (Basquin) with a Goodman
  correction for the 0 → peak cycle.

Below the crack-growth threshold the life is unlimited ("no fatigue failure"). The coefficients are
**placeholders** until you calibrate them: cycle one print to failure at a known load, then use
**Test-print data → Fatigue** or `calibrate.py fatigue`.

**Creep.** TPU keeps bending while a load is held. **Simulation → Creep under a held load…** (or
`simulate.py --creep`) re-solves the robot with the material softened to its state after
10 s … 1 week. It uses a log-time law, compliance +C per decade, default C = 0.06 for TPU and 0.01 for
PLA/PETG. That gives about +14 % deflection after 1 h and +22 % after a day. Calibrate C with a
**creep hold test** (tip angle readings over time at a constant load): Test-print data → Creep hold
test, or `calibrate.py creep`. Recovery after unloading, hysteresis and Mullins softening are not
modelled.

## 12. Inverse design

**Simulation → Inverse design…** (or `design_opt.py`) works backwards from what the robot must do:

| target | meaning |
|---|---|
| target angle | the robot must reach it… |
| max force / pressure | …with no more than this (default: the design's own actuator limit) |
| safety factor | max utilisation at the target angle ≤ 1 / SF (default 1.5) |
| min stiffness | lateral tip stiffness of the unloaded robot, N/mm (optional) |
| min fatigue cycles | life of 0 → target-angle cycles (optional) |
| optimise for | stiffest (default), least force, lightest, or largest safety margin |

- **Parametric TDCR designs:** searches notch depth / pitch / width, disk pitch, backbone size and
  tendon offset within ±40 % of the current values. The notch land is kept at ≥ 1.2 mm so the result
  stays printable. It uses Latin-hypercube samples, then Nelder–Mead refinement, about 45 simulations
  (2–3 min). The best design is written as `<design>_optimized.toml` (in `uploads/` from the app,
  `results/<design>/` from the CLI) with the search summary in its header. Open it with one click.
- **Opened parts (sliced files, meshes, pneumatic designs):** searches infill pattern × infill % ×
  wall loops with the virtual slicer and recommends the slicer settings.

Every candidate is simulated with the full model, including failure checks, contact and fatigue.
Candidates that meet all targets rank first. If none do, it shows the closest one and what it falls
short on. Always confirm the result with a real slice and a test print.

<a id="slicer-integration"></a>
## 13. Slicer integration

Simulate every file you slice, with no manual upload. Add the hook as a **post-processing script**:

| Slicer | Where |
|---|---|
| OrcaSlicer | Process → Others → Post-processing Scripts |
| Bambu Studio | Process → Others → Post-processing Scripts (show Advanced settings) |
| PrusaSlicer | Print Settings → Output options → Post-processing scripts |

Command (one line; the slicer appends the G-code path itself):

```text
pip install       softrobot-slicer-hook --launch
Windows exe       "C:\Path\to\SoftRobotSim.exe" hook --launch
source checkout   "C:\Path\to\python.exe" "C:\Path\to\softrobot-sim\tools\slicer_postprocess.py" --launch
```

- The hook copies the G-code into `uploads/`. It uses the slicer's output name, from
  `SLIC3R_PP_OUTPUT_NAME` in Orca/Prusa, else `slicer_latest.gcode`, or `--name`. It then tells the
  running app, which loads and simulates the file right away. `--launch` starts the app if it isn't
  running.
- The part's settings file `uploads/<name>.toml` is reused on every re-slice. Give `--config my.toml`
  to seed it the first time.
- The hook **never modifies the G-code** and always exits with code 0, so it cannot break slicing.
  Each run adds a line to `slicer_hook.log`.
- Bambu Studio and OrcaSlicer run post-processing scripts when the plate is exported or sent to the
  printer.

Alternative without a hook: `python app.py --watch "C:\Users\me\Documents\sliced"` imports every
sliced or mesh file saved into that folder (when the file has stopped growing). Use
`--open file.gcode.3mf` to load one file at start.

## 14. Command line

```powershell
python simulate.py examples/files/tdcr_tpu95.gcode.3mf          # sweep + report in results/tdcr_tpu95/
python simulate.py designs/tdcr_notched_tpu95.toml --export-stl   # parametric design, export STLs to print
python calibrate.py list                                          # material library
python calibrate.py bending --model my.gcode.3mf --data bend.csv --tag myprinter --fit-friction
python calibrate.py tensile --data z.csv --material TPU_95A --tag myprinter --orientation z
python calibrate.py failure --model my.gcode.3mf --load 34 --mode layer_separation --tag myprinter
python calibrate.py interface --data bond.csv --soft TPU --stiff PLA
python calibrate.py creep --model designs/tdcr_notched_tpu95.toml --data hold.csv --load 18 --tag myprinter
python calibrate.py fatigue --model my.gcode.3mf --load 20 --cycles 5000 --tag myprinter
python simulate.py designs/tdcr_notched_tpu95.toml --target-angle 90 --creep        # + creep drift
python simulate.py designs/tdcr3d_two_segment.toml --direction 30 --segment 2       # 3-D, one segment
python simulate.py designs/tdcr3d_two_segment.toml --workspace --payload 20 --samples 150
python design_opt.py designs/tdcr_notched_tpu95.toml --target-angle 120 --max-force 15 --min-cycles 1e5
python design_opt.py examples/files/tdcr_tpu95.gcode.3mf --target-angle 60 --infill 10,20,40 --walls 1,2,3
python app.py --watch "C:/Users/me/Documents/sliced"                                  # auto-simulate exports
python simulate.py designs/tdcr3d_custom_tendons.toml --segment 2 --direction 90     # individual [[tendon]] tables
python simulate.py examples/files/tdcr_tapered_2seg.stl --segment 1                   # tendons following mesh holes
```

In a terminal, a progress bar stays on the last line while the normal output scrolls above it
(`--no-progress` turns it off; it is left out when the output goes to a file or another program).

Run any script with `--help` for all options. Each `simulate.py` run writes `report.md` and
**`results.json`** (the key numbers for scripts: limits, every load step, stiffness, fatigue) to
`results/<name>/` or `--out`. [Tutorial 4](TUTORIALS.md#4-the-same-without-the-app-text-files-and-the-command-line)
shows the text-file and command-line workflow.

## 15. Typical workflows

**Designing a new TDCR**
1. Start from a parametric design (`designs/tdcr_notched_tpu95.toml`), change the dimensions and see
   the effect in seconds.
2. Model it in CAD, slice it, and open the `.gcode.3mf` to check the real print (walls, infill,
   multi-material).
3. Use the print-settings study, or inverse design, to pick infill and walls.
4. Print it, do one bend test, calibrate, and re-check the limits.

**From a requirement to a design**
1. Open the closest parametric design and run **Inverse design** with your target angle, force limit,
   safety factor and life.
2. Open the optimised design, check the bend, the limits and the fatigue line, then export STLs or
   model it in CAD.
3. Slice it with the slicer hook installed: every re-slice is simulated automatically.

**Why did my print fail?**
1. Open its sliced file, set the load range past the failure load, and press `L`.
2. Compare the predicted location and mode with the failed part.
3. Log the failure (**Test-print data → Observed failure**) so that future predictions use your
   printer's real strength.

**TPU grade or TPU + PLA?** Duplicate the part's settings with different `[materials]`, or use
`TPU_xxA` grades, and compare the max usable angle and the load needed.

## 16. Troubleshooting

| Problem | Fix |
|---|---|
| "No equilibrium" at high load | The robot buckles or the load exceeds what the solver can follow. Lower *Max load* or increase *Steps*. |
| The robot bends the wrong way, or the tendon is not found | Set `bend_direction` / `active` under `[tendons]`, check `axis` and `base`, and check that the lumen is a closed hole in the slice. |
| Gaps never close | The gap must be a recess open to one side. Check the Entity Tree shows notches or disks, and try a smaller `slice_thickness`. |
| Unexpected materials | Check `[materials]`: extruder numbers follow the slicer's filament slots. |
| Loading a big sliced file is slow | It is voxelised once per session. Use `voxel = 0.25` under `[part]` for faster, coarser loading. |
| The window does not open / is blank | Run `python app.py --browser` to check the app itself. The window needs the Microsoft Edge WebView2 Runtime (built into Windows 10/11; installable from Microsoft) and `pip install pywebview`. Without pywebview the app falls back to the browser. See `app.log` in the workspace. |
| The shortcut does nothing | It runs `pythonw.exe -m softrobot_sim app` in the checkout folder. If you moved the folder or changed Python, recreate it (*Help → Add to desktop & Start menu*). |
| The slicer hook does nothing | Check `slicer_hook.log` in the workspace (`softrobot-sim paths`). Is the app running, or was `--launch` given? Does the command use the right python.exe? |
| 3-D robot only bends one way | Each segment needs ≥ 3 tendons for every direction (2 = planar pair). Notched layouts open in one plane only; use `uniform` or `disks`. |
| Self-contact is the governing limit | The robot curls onto itself (or its disks touch) at that load. Results beyond it are not physical: lower *Max load*, shorten the robot or limit the bend. |
| A `[[tendon]]` error when loading | The message names the tendon and the problem (unknown key, hole number out of range, anchor beyond the tip). Holes are numbered as in the tendon editor; fix the table or open Simulation → Tendons…. |
| The tendon editor shows no holes | Holes must be closed in the slice, < `lumen_max_area` (15 mm²), off the centre line and start in the first quarter of the robot. A smaller `voxel` helps with holes under ~1 mm. You can still place tendons by position. |
| 3-D sweep is slow | Each step is a full 3-D solve (0.1–0.5 s). Use fewer *Steps*, a larger `slice_thickness` for sliced parts, or simulate one segment at a time. |
| Workspace map, design search or print-settings study is slow | These solve many independent cases and use several CPU cores (up to 8) automatically, with the same results as one at a time. `SOFTROBOT_SIM_WORKERS=4` sets the number of cores, `=1` turns it off (for example on a shared machine). Fewer workspace samples or study combinations also help. |
| Inverse design finds nothing feasible | Relax a target (higher max force, lower safety factor), or widen the search by editing the design first. The result table shows what each candidate falls short on. |
