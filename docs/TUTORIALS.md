# Tutorials

Step-by-step walk-throughs, from a first look to your own multi-segment robot. Each one takes 5–15
minutes and uses files that come with the app. The [user guide](USER_GUIDE.md) explains every
window and setting in more detail; the [design file reference](DESIGN_FILES.md) lists every key.

- [1. Your first simulation](#1-your-first-simulation)
- [2. Simulating your own printed robot](#2-simulating-your-own-printed-robot)
- [3. A multi-segment robot with the tendon editor](#3-a-multi-segment-robot-with-the-tendon-editor)
- [4. The same without the app: text files and the command line](#4-the-same-without-the-app-text-files-and-the-command-line)
- [5. A design without CAD, then inverse design](#5-a-design-without-cad-then-inverse-design)
- [6. Calibrating with one bend test](#6-calibrating-with-one-bend-test)

---

## 1. Your first simulation

**Goal:** open an example, watch it bend, and find out what limits it. *(5 minutes)*

1. Start the app. On the start screen click **Notched TDCR**. The robot loads and the load sweep runs
   by itself (a few seconds).
2. **Watch it bend.** Press `Space` (or ▶ under the viewport) to play the sweep. The colour is the
   *utilisation*: blue is far from failing, red is at 1.0 = failure.
3. **What limits it?** The *Component Inspector* on the right shows **Limits & key numbers**: the
   maximum usable angle, the tendon force it needs, and what sets the limit. For this robot it is
   *Gap closure*: the notches close before anything breaks. Press `L` to jump to that moment.
4. **Look inside.** Click anywhere on the robot. The inspector shows that cross-section: the stress
   map, the neutral axis and the utilisation of every failure mode. Click a notch in the *Entity
   Tree* (top right) to see its stress concentration (Kt).
5. **The plots** in the bottom dock show the angle against the tendon force (with the limits as
   vertical lines), utilisation against force, and utilisation along the robot.
6. **Change something.** Open the **Settings** tab (right). Change *Notches → depth* from 2.5 to 3.0
   and click **Apply & re-simulate**. The robot gets softer: more angle for the same force, but the
   notch roots work harder. Click **Revert** to go back.
7. **Keep the result.** *File → Write report* writes a Markdown report with figures to
   `results/<name>/`.

Try the other examples on the start screen the same way: **PneuNet actuator** (air pressure instead
of a tendon), **3-D, two segments** and **Tapered mesh** (tutorial 3).

## 2. Simulating your own printed robot

**Goal:** get a correct simulation of a robot you designed. *(15 minutes)*

**a. Make the CAD simulator-friendly.** Most of this is how you would design it anyway:

- Model the robot **straight**, along one axis, with the clamped end at one end. The longest
  dimension is taken as the robot axis (or set `axis`).
- Tendon holes must be **closed holes** in the cross-section, smaller than 15 mm² (larger holes are
  treated as a bore), and at least 0.4 mm off the centre line. A hole should start in the first quarter
  of the robot. It may end part-way (the tendon is then tied off there).
- Notches and gaps between disks must be **open to one side** so the simulator can see them close.
- For two materials (TPU + PLA disks), make them separate bodies and give each its own extruder.
- Pneumatic actuators: closed chambers connected by a channel, with an optional strain-limiting
  layer as its own body.

See [Preparing your robot](USER_GUIDE.md#preparing-your-robot-for-the-simulator) for the full list.

**b. Slice it** as you would for printing (walls, infill and materials matter) and export the
**sliced file**: Bambu Studio / OrcaSlicer *File → Export → Export sliced file* (`.gcode.3mf`),
or a `.gcode` from PrusaSlicer (binary G-code off) or Cura. An STL also works, but is treated as 100 %
solid.

**c. Open it:** drag the file onto the left panel (or *File → Open*). The first time, the app writes
a settings file `<your file>.toml` next to it with its best guesses. Loading a sliced file takes about
30 s to a few minutes.

**d. Check the guesses** in the **Settings** tab, then **Apply & re-simulate**:

| Setting | Check that… |
|---|---|
| type | `tdcr` (tendons) or `pneumatic` |
| axis / base | the robot axis and which end is clamped are right (the clamp is drawn grey) |
| clamp length | matches how much of the base your clamp holds |
| materials | each extruder number has the right material (TPU grade, PLA, …) |
| max force / max pressure | covers the range you will actually use |

**e. Check what was found.** The *Entity Tree* should list the notches or disks and the tendon lumen.
If the robot bends the wrong way, set *bend direction* under Tendons, or place the tendons yourself
(tutorial 3).

**f. Read the results** as in tutorial 1. Remember: library materials are typical values. Stiffness
and angles are usually within 3–10 %; failure loads are indicative until you calibrate (tutorial 6).

## 3. A multi-segment robot with the tendon editor

**Goal:** define which tendon runs where and where each is tied off, all with the mouse. *(10 minutes)*

1. On the start screen click **Tapered mesh** (`examples/files/tdcr_tapered_2seg.stl`). It is a
   tapered TPU 85A robot with six holes: three end 60 mm from the clamp, three run to the tip.
2. Open **Simulation → Tendons…**. The editor shows the cross-section at the base, with the six
   detected holes (dashed) and the six tendons of this example, coloured by segment. The bar underneath
   is the robot's length: the coloured bands are the two segments.
3. **Select a tendon** by clicking it. The dialog shows its settings:
   - *Follows*: the hole it runs in. It follows that hole all the way, even as the robot tapers.
   - *Tied off at*: **the tip**, or a distance from the clamp. A tendon in a hole that ends early is
     tied off where the hole ends.
   - *Max force* and, under **More parameters**, friction, pretension, knot diameter and the material
     under the knot. Leave a field blank to use the default shown.
4. **Try it yourself.** Click **Remove tendon** on all six (or start from your own file), then:
   - Click **Add a segment (equally spaced)…**: 3 tendons, first tendon at 0°, tied off at 60 mm, *put each
     tendon in the nearest hole* ticked. They land in holes 1, 3 and 5 (0°, 120°, 240°).
   - Click it again: 3 tendons, first at 60°, tied off at the full length (the tip). They land in holes
     2, 4 and 6.
   - Or click directly on a hole to add one tendon there.
5. **Move a segment.** Drag a segment's marker along the length bar to change where all its tendons are
   tied off. Click the bar elsewhere to look at the cross-section at that point.
6. Click **Save & re-simulate**. The tendons are written to `tdcr_tapered_2seg.toml` as `[[tendon]]`
   tables, and the robot is simulated in 3-D.
7. **Steer it.** The toolbar now has **Direction** (degrees around the axis), **Segment** (one segment
   or all) and **Payload**. Set Segment 2, Direction 90, and click **Simulate**: only the tip bends,
   toward +Y. Rotate the view with the mouse.
8. **Where can it reach?** *Simulation → Workspace & payload map (3-D)…* simulates many random
   combinations of both segments and colours each tip position by how close it is to failing.

The same editor works for parametric designs (positions are then angle and distance from the axis)
and for sliced files. On a sliced part, **Back to automatic tendon** returns to the default (one
tendon in the hole farthest from the centre, planar model).

## 4. The same without the app: text files and the command line

**Goal:** do tutorial 3 in a text editor and a terminal, which is also the easy way for scripts and
AI assistants. *(10 minutes)*

Everything the app does is stored in plain TOML files, and the app re-reads them (`F5`). Open
`examples/files/tdcr_tapered_2seg.toml` in any text editor. Each tendon is one table:

```toml
[[tendon]]
name = "S1 0deg"
hole = 1                   # follow detected hole 1 (numbered by angle, as in the editor)

[[tendon]]
name = "S2 60deg"
hole = 2
max_force = 15.0           # N, overrides the default from [tendons]
```

For a parametric design, or a tendon that is not in a hole, give a position instead:

```toml
[[tendon]]
name = "left"
angle_deg = 90.0           # around the axis
radius = 8.0               # mm from the centre line
anchor = 70.0              # tied off 70 mm from the clamp ("tip" or left out = the tip)
```

`designs/tdcr3d_custom_tendons.toml` is a fully commented design built this way. Then run it:

```powershell
python simulate.py designs/tdcr3d_custom_tendons.toml --segment 2 --direction 90
python simulate.py designs/tdcr3d_custom_tendons.toml --workspace --payload 10
```

The first run takes a few seconds. The workspace map solves 120 tendon combinations in 3-D; they are
independent, so they run on several CPU cores at once and take about a minute (less with
`--samples 40`). Each run prints the key numbers and writes `results/<name>/`:

- `report.md`: report with figures,
- `results.json`: the same numbers for scripts: governing limit, max usable angle, every load step
  (angle, tip position, utilisation, gap closure, self-contact), stiffness, fatigue, creep,
- `workspace.json` / `workspace.png` with `--workspace`.

```powershell
python -c "import json; r = json.load(open('results/tdcr3d_custom_tendons/results.json')); print(r['governing'], r['max_usable_angle_deg'])"
```

Mistakes in a file are reported clearly when it is loaded, for example
`tendon 'S1 240deg': hole must be 1 .. 6 (the detected holes)`. Every key is listed in the
[design file reference](DESIGN_FILES.md).

## 5. A design without CAD, then inverse design

**Goal:** go from an idea to a printable design. *(15 minutes)*

1. **File → New design (no CAD)…**: pick *Notched TDCR*, name it `my_robot`, **Create & open**. A copy
   is saved in your uploads folder and opened.
2. The **Settings** tab now shows the whole design as a form: length and layout, backbone shape and
   size, notches or disks, tendons, materials, print orientation and loads. Change the layout to
   *disks*: the disk fields appear with starting values. **Apply & re-simulate** after each change.
3. **Let it search.** *Simulation → Inverse design…*: enter a target angle (e.g. 120°), the largest
   force you can pull (e.g. 15 N), a safety factor (1.5) and, optionally, a minimum stiffness or fatigue
   life. It tries about 45 variants (2–3 minutes) and writes the best one as
   `my_robot_optimized.toml`; open it with one click.
4. **Print it.** `python simulate.py uploads/my_robot_optimized.toml --export-stl` writes one STL per
   material. Load them into your slicer as one object with parts, assign the extruders, slice, and open
   the sliced file (tutorial 2) to check the real print.

## 6. Calibrating with one bend test

**Goal:** make the predictions match your printer and filament. *(30 minutes, mostly printing)*

1. Print the robot (or the notched example). Clamp it, hang known weights on the tendon (or pull with a
   force gauge) and measure the tip angle at 4–6 forces.
2. Bottom dock → **Test-print data → Bend test**. Click **Example data** to see the format, then enter
   your force/angle pairs and a tag (e.g. `myprinter`); leave *Fit friction* ticked.
3. Click **Fit model to test**. It saves a calibrated material such as `TPU_95A@myprinter`. Select it under Settings →
   materials, and the simulation now uses your measured stiffness and friction.

[TEST_PROCEDURE.md](TEST_PROCEDURE.md) explains this and the other tests (tensile, failure, bond,
creep, fatigue).
