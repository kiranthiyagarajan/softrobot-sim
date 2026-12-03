# User guide

SoftRobot Sim predicts how a 3-D printed **tendon-driven continuum robot (TDCR)** or **pneumatic bending
actuator** bends under load, where stress concentrates, and when it fails by layer-line separation,
tearing, rupture or TPU↔PLA/PETG debonding. It works for any TPU grade and for TPU + PLA/PETG
multi-material prints.

- [1. Install and start](#1-install-and-start)
- [2. Choosing an input file](#2-choosing-an-input-file)
- [3. The window](#3-the-window)
- [4. Reading the results](#4-reading-the-results)
- [5. Settings for your part](#5-settings-for-your-part)
- [6. Calibrating with test prints](#6-calibrating-with-test-prints)
- [7. Print-settings study](#7-print-settings-study-no-re-slicing)
- [8. Command line](#8-command-line)
- [9. Typical workflows](#9-typical-workflows)
- [10. Troubleshooting](#10-troubleshooting)

---

## 1. Install and start

Requires Python **3.11 or newer**.

```powershell
git clone https://github.com/kiranthiyagarajan/softrobot-sim.git
cd softrobot-sim
python -m pip install -r requirements.txt
python app.py
```

The app opens `http://localhost:8765` in your browser. Use `python app.py --no-browser` to skip
opening it, or `--port 9000` to use another port. Stop the app with `Ctrl+C` in the terminal.
The page loads Three.js, Chart.js and the Roboto font from public CDNs, so the browser needs internet
access the first time.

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
about 4 minutes). The result is cached for the session.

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

## 6. Calibrating with test prints

The bottom dock's **Test-print data** tab offers four calibrations: bend test, tensile coupon, observed
failure and bond test. Each saves a calibrated material `name@tag` in `data/materials_user.toml`; select
it in Settings → materials. Click **Example data** to see the format.

The step-by-step procedure (what to print, how to clamp, how to measure the angle, which test matters
most) is in **[TEST_PROCEDURE.md](TEST_PROCEDURE.md)**. In short: **one bend test of your robot** is the
most valuable test, because it fits stiffness and tendon friction together.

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

## 8. Command line

```powershell
python simulate.py examples/files/tdcr_tpu95.gcode.3mf          # sweep + report in results/tdcr_tpu95/
python simulate.py designs/tdcr_notched_tpu95.toml --export-stl   # parametric design, export STLs to print
python calibrate.py list                                          # material library
python calibrate.py bending --model my.gcode.3mf --data bend.csv --tag myprinter --fit-friction
python calibrate.py tensile --data z.csv --material TPU_95A --tag myprinter --orientation z
python calibrate.py failure --model my.gcode.3mf --load 34 --mode layer_separation --tag myprinter
python calibrate.py interface --data bond.csv --soft TPU --stiff PLA
```

Run any script with `--help` for all options.

## 9. Typical workflows

**Designing a new TDCR**
1. Start from a parametric design (`designs/tdcr_notched_tpu95.toml`), change the dimensions and see
   the effect in seconds.
2. Model it in CAD, slice it, and open the `.gcode.3mf` to check the real print (walls, infill,
   multi-material).
3. Use the print-settings study to pick infill and walls.
4. Print it, do one bend test, calibrate, and re-check the limits.

**Why did my print fail?**
1. Open its sliced file, set the load range past the failure load, and press `L`.
2. Compare the predicted location and mode with the failed part.
3. Log the failure (**Test-print data → Observed failure**) so that future predictions use your
   printer's real strength.

**TPU grade or TPU + PLA?** Duplicate the part's settings with different `[materials]`, or use
`TPU_xxA` grades, and compare the max usable angle and the load needed.

## 10. Troubleshooting

| Problem | Fix |
|---|---|
| "No equilibrium" at high load | The robot buckles or the load exceeds what the solver can follow. Lower *Max load* or increase *Steps*. |
| The robot bends the wrong way, or the tendon is not found | Set `bend_direction` / `active` under `[tendons]`, check `axis` and `base`, and check that the lumen is a closed hole in the slice. |
| Gaps never close | The gap must be a recess open to one side. Check the Entity Tree shows notches or disks, and try a smaller `slice_thickness`. |
| Unexpected materials | Check `[materials]`: extruder numbers follow the slicer's filament slots. |
| Loading a big sliced file is slow | It is voxelised once per session. Use `voxel = 0.25` under `[part]` for faster, coarser loading. |
| The page is blank | The browser needs internet access the first time to load Three.js and Chart.js from their CDNs. |
