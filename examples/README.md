# Examples

Every example opens in the app (Resource Browser on the left, or File → Open) and runs from the
command line. Each one shows a different part of the simulator; the table says what to look at.
Commands are for a source checkout. With the installed app, use `softrobot-simulate …` or
`SoftRobotSim.exe simulate …` instead of `python simulate.py …`.

## Parametric designs (`designs/`, no CAD needed, a few seconds each)

| File | What it shows | Try |
|---|---|---|
| `tdcr_notched_tpu95.toml` | The basic notched TPU 95A TDCR: bending, notch-root stress (Kt), gap closure. Start here. | `python simulate.py designs/tdcr_notched_tpu95.toml` |
| `tdcr_disks_tpu85_pla.toml` | TPU 85A tube with printed PLA disks: multi-material debond, disk contact, self-contact at large bends. | `python simulate.py designs/tdcr_disks_tpu85_pla.toml` |
| `tdcr3d_two_segment.toml` | 3-D robot, two segments of three tendons from `[[segments]]` (equally spaced shorthand), pretension, workspace map. | `python simulate.py designs/tdcr3d_two_segment.toml --direction 30 --workspace` |
| `tdcr3d_custom_tendons.toml` | The same kind of robot with **every tendon written out** as a `[[tendon]]` table (what the tendon editor saves), per-tendon force and friction. | `python simulate.py designs/tdcr3d_custom_tendons.toml --segment 2 --direction 90` |
| `pneunet_tpu85_pla.toml` | Pneumatic PneuNet bending actuator, TPU 85A with a PLA strain-limiting layer. | `python simulate.py designs/pneunet_tpu85_pla.toml` |

## Example input files (`examples/files/`)

Each file has its settings in a `.toml` of the same name next to it. Open that file to see what can
be set (or use the Settings tab in the app).

| File | What it shows | Try |
|---|---|---|
| `tdcr_tpu95.gcode.3mf` | A **sliced** Bambu Studio file: the robot as printed (walls, infill, bead widths). About 30 s to load. | `python simulate.py examples/files/tdcr_tpu95.gcode.3mf` |
| `tdcr_notched_80mm.stl` | The same robot as an **unsliced mesh** (assumed 100 % solid). | `python simulate.py examples/files/tdcr_notched_80mm.stl` |
| `tdcr_tapered_2seg.stl` | A **tapered two-segment** robot from a mesh: six tendons following converging holes (`hole = N`), three of them in blind holes that end part-way (segment 1). Simulated in 3-D. Made by `make_tapered_tdcr.py`. | `python simulate.py examples/files/tdcr_tapered_2seg.stl --segment 2 --direction 90` |
| `pneunet_project.3mf` | A two-material **3MF project** (TPU 85A body + PLA strain layer, one extruder each). | `python simulate.py examples/files/pneunet_project.3mf` |
| `pneunet_tpu85_body.stl`, `pneunet_pla_strain_layer.stl` | The PneuNet as two separate STLs, ready to slice. | — |
| `coli_tdcr_h2d.gcode.3mf` | A **published robot** (CoLI, Tang & Xiao 2026), sliced for the Bambu H2D: TPU 95A backbone + PLA disks. Used for validation. 26 MB, about 4 minutes to load. Not in the pip package. | `python simulate.py examples/files/coli_tdcr_h2d.gcode.3mf` |

## Making geometry with a script

`make_tapered_tdcr.py` writes `tdcr_tapered_2seg.stl` with only numpy and scipy. Change the
numbers to make your own variant, or copy it as a starting point for generated geometry:

```powershell
python examples/make_tapered_tdcr.py --length 150 --r-base 6 --r-tip 3 --out uploads/my_taper.stl
copy examples\files\tdcr_tapered_2seg.toml uploads\my_taper.toml
python simulate.py uploads/my_taper.stl
```

The mesh is closed, so the same STL can be sliced and printed.

## Material pack (`examples/packs/`)

`silicone_casting_example.toml` adds two casting silicones and shows the `cast` (moulded, isotropic)
process. In the app: File → Material packs… → *Install example*, or
`softrobot-sim packs import examples/packs/silicone_casting_example.toml`.

## Calibration data (`test_data/`)

`test_data/examples/` has synthetic bend, tensile and creep data in the format the calibration
expects. `test_data/templates/` has empty CSV templates to fill in with your own measurements. In the
app, each calibration in the *Test-print data* tab has an **Example data** button. See
[docs/TEST_PROCEDURE.md](../docs/TEST_PROCEDURE.md) for what to print and measure.
