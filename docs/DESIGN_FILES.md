# Design and settings file reference

Every setting of the simulator is stored in plain TOML text files, so you can change things in the app
or in any text editor, and scripts or AI assistants can write them directly. The app's forms (Settings
tab, tendon editor, File → New design) read and write exactly these keys, keeping your comments. After
editing a file by hand, press `F5` (File → Reload) in the app.

There are two kinds of file:

- **Design files** (`designs/*.toml`, or anything made with File → New design) describe a robot by its
  dimensions; no CAD needed. See [Design files](#design-files).
- **Settings files** (`<file>.toml` next to a sliced file, mesh or 3MF) say how to simulate that
  geometry. See [Settings files for sliced files and meshes](#settings-files-for-sliced-files-and-meshes).

Units everywhere: **mm, N, MPa** (pressure in **kPa** where the key says so), angles in degrees.
Material names are any name from the Material Library: built-in (`TPU_95A`, `PLA`, `PETG`, …),
interpolated grades (`TPU_92A`), your calibrations (`TPU_95A@myprinter`) or pack materials.

Complete, commented examples are in `designs/` and `examples/files/`; the
[examples index](../examples/README.md) says what each shows.

---

## Design files

### Top level

| Key | Values | Meaning |
|---|---|---|
| `name` | text | shown in the app and the report |
| `type` | `tdcr` (default), `tdcr3d`, `pneumatic` | robot type. A `tdcr` with `[[segments]]` or `[[tendon]]` tables is simulated in 3-D (same as `tdcr3d`). |
| `process` | `fdm` (default), `cast`, or one from a material pack | how it is made: `fdm` = printed in layers (interlayer weakness), `cast` = moulded (isotropic) |
| `model` | `beam` (default), `voxel` | `voxel` builds the TDCR as a voxel part (like a sliced file) instead of the fast beam model; its settings then go in `[simulation.*]` tables as for pneumatic designs |

### `[geometry]` (TDCR)

| Key | Default | Meaning |
|---|---|---|
| `length` | required | robot length from the clamp to the tip (not used with `[[segments]]`, whose lengths add up) |
| `layout` | `uniform` | `uniform` (plain backbone), `notched` (cut-outs that close when bending; open in one plane only), `disks` (soft backbone with spacer disks) |
| `base_angle_deg` | `90` | direction of the robot: 90 = pointing up, 0 = horizontal, -90 = hanging down (matters with gravity or payload) |

### `[backbone]`

| Key | Used with `shape` | Meaning |
|---|---|---|
| `shape` | | `rect` (default), `circle`, `tube`, `rect_tube` |
| `height`, `width` | `rect`, `rect_tube` | section size; height is along the bending direction |
| `diameter` | `circle`, `tube` | outer diameter |
| `inner_diameter` | `tube` | bore diameter |
| `wall` | `rect_tube` | wall thickness |
| `material` | all | backbone material, e.g. `TPU_95A` |

### `[notches]` (layout `notched`)

| Key | Default | Meaning |
|---|---|---|
| `pitch` | required | distance between notches along the robot |
| `width` | required | axial width of the gap (it closes when the robot bends this much) |
| `depth` | required | how deep the notch cuts into the backbone |
| `side` | `both` | `both` sides, only the `tendon` side, the `opposite` side, or `alternating` |
| `root_radius` | width / 2 | fillet at the notch root (sets the stress concentration Kt) |
| `start` | pitch | position of the first notch from the clamp |
| `end_margin` | pitch / 2 | solid length kept at the tip |

### `[disks]` (layout `disks`)

| Key | Default | Meaning |
|---|---|---|
| `pitch` | required | disk spacing |
| `thickness` | required | disk thickness along the robot |
| `diameter` | required | disk outer diameter (tendons run through the disks) |
| `material` | required | disk material, e.g. `PLA`, `PETG`, `TPU_98A` |
| `join` | `stacked` | `stacked` (printed on the backbone, planar bond) or `sleeve` (around the backbone) |
| `fillet_radius` | `0.3` | fillet where disk meets backbone |

### `[tendons]`

| Key | Default | Meaning |
|---|---|---|
| `offset` | required without `[[tendon]]`/`[[segments]]` | distance of the (single, planar) tendon from the axis |
| `hole_diameter` | `1.2` | tendon hole (lumen) diameter |
| `antagonist` | `true` | a second hole on the opposite side (planar model) |
| `friction_mu` | `0` | capstan friction between tendon and holes |
| `pretension` | `0` | N on every tendon (3-D robots: antagonistic co-contraction) |
| `tip_anchor_thickness` | `2.0` | material under the knot or crimp at the anchor (pull-through check) |
| `knot_diameter` | 2 × hole | knot or crimp diameter |

In `[[tendon]]` tables (below), `friction_mu`, `pretension`, `knot_diameter` and
`anchor_thickness` can be set per tendon; these values are the defaults.

### `[[tendon]]`: individual tendons (3-D)

One table per tendon. This is what the tendon editor (Simulation → Tendons…) writes.

| Key | Meaning |
|---|---|
| `name` | optional label (shown in the editor and the report) |
| `angle_deg` + `radius` | position: angle around the axis (designs: 0 = +y, 90 = +z) and distance from the centre line |
| `hole` | sliced files and meshes only, instead of a position: follow detected hole number `n` (see below) |
| `anchor` | where the tendon is tied off: mm from the clamp, or `"tip"`. Left out: the tip (or, with `hole`, where that hole ends) |
| `segment` | instead of `anchor` in a design with `[[segments]]`: tied off at the end of segment `k` |
| `max_force` | largest pull [N] (default: `[loads] max_tendon_force` for designs, `[tendons] max_force` for parts) |
| `friction_mu`, `pretension`, `knot_diameter`, `anchor_thickness` | per-tendon values (defaults from `[tendons]`) |

Tendons tied off at the same place (within 0.5 mm) form a **segment**. A segment's actuation is a
bending direction and a force; it is split over that segment's tendons (each tendon only pulls).
Tendons of distal segments run through, and load, the proximal ones. A segment needs at least 3
tendons to bend in every direction (2 opposite tendons = one plane).

The file is checked when it is loaded. Unknown keys, a `hole` number that does not exist, an anchor
beyond the tip, a negative force or a duplicate name are refused with the tendon's name in the message;
odd but possible things (a tendon on the centre line, an anchor past the end of its hole) give a warning.

### `[[segments]]`: equally spaced tendons (3-D shorthand)

| Key | Meaning |
|---|---|
| `length` | segment length; segments are stacked from the clamp |
| `tendons` | number of tendons, equally spaced around the axis, tied off at the end of this segment |
| `radius` | their distance from the axis |
| `phase_deg` | angle of the first tendon |
| `max_force` | largest pull [N] |

The tendon editor turns `[[segments]]` into individual `[[tendon]]` tables when it saves.

### `[print]`

| Key | Default | Meaning |
|---|---|---|
| `orientation` | `vertical` | `vertical` (standing, layers across the robot), `flat_y` (lying, layers normal to the bending direction), `flat_z` (lying on its side) |
| `layer_height` | `0.2` | layer height |
| `line_width` | `0.4` | extrusion width (printability warnings) |

### `[loads]`

| Key | Default | Meaning |
|---|---|---|
| `max_tendon_force` | `30` | end of the load sweep [N] (3-D: default `max_force` of each tendon) |
| `steps` | `25` | load steps in the sweep |
| `tip_force` | `[0, 0]` | constant tip force [N] (planar x, y) |
| `gravity` | `false` | include self-weight |
| `antagonist_pretension` | `0` | planar model: pull on the opposite tendon [N] |
| `payload_g` | `0` | 3-D: tip payload [g] for the workspace payload map |

### `[workspace]` (3-D)

| Key | Default | Meaning |
|---|---|---|
| `samples` | `150` | random actuations simulated for the workspace map |

### Pneumatic designs (`type = "pneumatic"`)

`[body]`: `material`, `n_chambers`, `chamber_length`, `wall_between` (end walls), `gap` (between chamber
blocks, 0 = continuous), `cavity_width`, `cavity_height`, `wall_top`, `wall_side`, `base` (material under
the chambers, holds the air channel), `corner_radius`, `base_cap`, `tip_cap` (solid ends),
`channel_width`, `channel_height`.

`[strain_limit]`: `material` (`PLA`, `PETG`, `TPU_98A` or `none`) and `thickness`.

Pneumatic designs (and TDCR designs with `model = "voxel"`) are analysed like a sliced part, so their
simulation settings are the settings-file tables below with `simulation.` in front:
`[simulation.part]`, `[simulation.pneumatic]`, `[simulation.loads]`, `[simulation.tendons]`,
`[[simulation.tendon]]`. See `designs/pneunet_tpu85_pla.toml`.

---

## Settings files for sliced files and meshes

Written next to the file the first time it is opened (`my_robot.gcode.3mf` → `my_robot.toml`), with
the simulator's guesses. Change it in the Settings tab or a text editor.

### `[part]`

| Key | Default | Meaning |
|---|---|---|
| `type` | `tdcr` | `tdcr` or `pneumatic` |
| `process` | `fdm` | `fdm`, `cast`, or a pack process |
| `axis` | `auto` | robot axis in the file's build coordinates: `auto` (longest), `x`, `y`, `z` |
| `base` | `min` | clamped end: `min` or `max` along the axis |
| `clamp_length` | `0` | mm of the base held in the clamp (not simulated) |
| `slice_thickness` | `0.4` | mm per simulated cross-section (merges print layers; smaller = finer, slower) |
| `voxel` | `0.1` | pixel size for reading the geometry (smaller for small holes, larger to load faster) |
| `layer_height` | `0.2` | meshes and 3MF projects: layer height assumed for the layer direction |
| `object` | `""` | on a plate with several objects: part of the name of the one to simulate |
| `print_orientation` | `auto` | `auto` (from the sliced file), `vertical`, `flat_y`, `flat_z` |
| `contact_window` | `8.0` | mm, advanced: window used to find gaps that close |

### `[materials]`

One line per extruder or filament slot, as numbered in the slicer: `1 = "TPU_95A"`, `2 = "PLA"`.

### `[tendons]` (type `tdcr`)

| Key | Default | Meaning |
|---|---|---|
| `max_force` | `30` | end of the load sweep [N]; default `max_force` of each `[[tendon]]` |
| `friction_mu` | `0.1` | capstan friction |
| `bend_direction` | `auto` | without `[[tendon]]`: which hole is pulled. `auto` = the hole farthest from the centre, or `+x`, `-x`, `+y`, `-y`, or an angle |
| `active` | `auto` | without `[[tendon]]`: pull detected lumen number `n` (0-based) |
| `offset` | `0` | without a detected hole: tendon offset [mm] (use with `bend_direction`) |
| `antagonist_pretension` | `0` | planar model: pull on the opposite hole [N] |
| `pretension` | `0` | with `[[tendon]]`: N on every tendon |
| `tip_anchor_thickness` | `2.0` | material under the knot |
| `knot_diameter` | `2.0` | knot or crimp diameter |
| `lumen_max_area` | `15` | mm²: holes larger than this are treated as a bore, not a tendon hole |

### `[[tendon]]`

As for designs, with `hole = n` to follow a detected hole along the robot. Holes are numbered by their
angle around the axis (0° = first slice-plane axis, e.g. +X, 90° = second, e.g. +Y), as shown in the
tendon editor. `angle_deg` / `radius` positions are measured from the robot's centre line in the same
slice-plane axes. With `[[tendon]]` tables the part is simulated in 3-D.

### `[pneumatic]` (type `pneumatic`)

| Key | Default | Meaning |
|---|---|---|
| `max_pressure_kPa` | `100` | end of the pressure sweep |
| `corner_radius` | `0.2` | chamber corner radius as printed (stress concentration) |
| `bend_direction` | `auto` | the side the chambers sit on, measured from the section centre: `auto` (found from the chambers' offset) or `+x`, `-x`, `+y`, `-y`, or an angle |

### `[loads]`

| Key | Default | Meaning |
|---|---|---|
| `steps` | `25` | load steps |
| `tip_force` | `[0, 0]` | constant tip force [N] |
| `gravity` | `false` | include self-weight |
| `base_angle_deg` | `90` | robot pointing up (90), horizontal (0), down (-90) |

---

## Results files

`simulate.py` (and the app's *File → Write report*) write to `results/<name>/`:

| File | Content |
|---|---|
| `report.md` + `*.png` | report with figures |
| `results.json` | command line: the key numbers for scripts. `governing`, `max_usable_angle_deg`, `load_at_limit`, `limits` (every limit with load, angle, where), `sweep` (per step: load, angle, tip position, max utilisation and its mode, gap closed, self-contact), `tip_stiffness_N_per_mm`, `fatigue`, and with the options `load_for_target_angle`, `creep`, `workspace` |
| `workspace.json` / `workspace.png` | with `--workspace`: every sampled pose |
