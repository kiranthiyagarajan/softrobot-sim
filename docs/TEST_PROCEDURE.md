# Test prints: how to calibrate the simulator with your own printer

The library materials are typical datasheet values. Your printer, filament batch, temperature, speed and
moisture can change a printed part's stiffness by ±30 % and its interlayer strength even more. A few cheap
tests make the simulator match **your** prints. Each test writes a calibrated material such as
`TPU_95A@myprinter` to `data/materials_user.toml`. You then select that material in the part's settings.

**Order of priority** (most value per hour first):

1. **Bend test of the robot itself** fits stiffness and tendon friction. This is the single most useful
   test. In validation B2 a tensile-coupon modulus made predictions *worse* than the datasheet, while
   bending results are what you actually care about.
2. **Observed failures**: whenever a print breaks, log the load and the mode.
3. **Z tensile coupons** give interlayer strength, which drives layer-line separation.
4. **Bond coupons** are only needed for TPU + PLA/PETG prints.
5. **XY tensile coupons** are optional, for the full stress–strain curve.

Always print test pieces with **the same slicer profile** as the robot: nozzle, layer height,
temperatures, speed, walls, infill and cooling.

---

## 1. Bend test (tendon-driven robot)

**You need:** the printed robot, a rigid clamp, a tendon (braided fishing line or Dyneema), a force gauge
or a set of hanging weights, and a phone camera on a tripod.

1. **Clamp** the base exactly as in the simulation. The clamp length is in the part's `.toml`
   (`clamp_length`, which is also in the UI under Settings). The robot should hang or stand in the same
   direction as in the simulation; gravity matters for long, soft robots.
2. **Route the tendon** through the lumen and anchor it at the tip, as in the real design.
3. **Mark the tip direction**: glue a thin straight pin or a strip of tape along the tip axis so that the
   tip angle is easy to read in photos.
4. **Load in steps.** Use 8–15 steps from zero up to the largest force you will use, or until disks or
   notches touch. Pull the tendon **at the base**, straight along the robot axis, with the force gauge
   (or hang weights over a low-friction pulley). Wait 5–10 s at each step for TPU creep, then photograph
   from the front, perpendicular to the bending plane.
5. **Unload** in the same steps if you want to see hysteresis. Mark these rows as `unload`; the fit
   ignores them.
6. **Measure the tip angle** in each photo: the angle between the base tangent and the tip tangent, for
   example with ImageJ's angle tool or any protractor app.
7. **Repeat** the loading 3 times and use the mean. The first loading of a fresh TPU print is often
   stiffer (Mullins effect), so run one pre-cycle and discard it.

Write the CSV (template: `test_data/templates/bend_tendon_template.csv`):

```csv
tendon_force_n,angle_deg,direction
0,0,load
2.5,19.2,load
5.0,37.3,load
...
```

Then fit it, either in the UI (bottom dock → **Test-print data → Bend test → Fit model to test**) or
from the command line:

```powershell
python calibrate.py bending --model my_tdcr.gcode.3mf --data bend.csv --tag myprinter --fit-friction
```

The fit scales the soft material's stiffness (`modulus_scale`) and, with `--fit-friction`, fits the
tendon friction μ.

**Pneumatic actuators:** use `bend_pressure_template.csv` (`pressure_kpa, angle_deg, direction`) and
leave friction off. Measure the pressure at the actuator inlet, not at the regulator.

**Tips**
- If the fitted `modulus_scale` is outside 0.5–1.5, check the clamp (slipping or compliant) and the
  material assignment before trusting it.
- A fitted μ above about 0.3 usually means the tendon rubs on sharp lumen exits. Chamfer or fillet
  the exits; the simulator also flags tendon cutting there.
- Fit using angles **below** contact (before notches or disks touch). After contact the stiffness is
  governed by geometry, not material.

---

## 2. Observed failure

When a printed robot fails, note the load at failure, where it failed and how:

| Mode | What it looks like |
|---|---|
| `layer_separation` | a clean crack along a layer line, perpendicular to the build direction |
| `tearing` | a crack growing from a notch root or a weld line, ragged edges |
| `rupture` | the filament itself broke along the extrusion direction |
| `debond` | TPU separated from PLA/PETG at the material boundary |
| `wall_layer_separation` / `corner_layer_separation` / `wall_rupture` | pneumatic chamber walls |

Log it in `test_data/templates/failure_log_template.csv` and calibrate:

```powershell
python calibrate.py failure --model my_tdcr.gcode.3mf --load 34 --mode layer_separation --tag myprinter
```

The matching capacity is scaled so that the model fails at the observed load. Future designs printed with
the same settings inherit that calibration.

---

## 3. Tensile coupons (XY and Z)

Print ISO 527-2 type 1A/1BA or ASTM D638 type IV/V dog-bones with the robot's settings. Make 3–5 of each:

- **XY**: printed flat, pulled along the rasters. This gives the in-plane curve.
- **Z**: printed upright, pulled across the layers. This gives interlayer strength and strain.

Pull them at 50–100 mm/min (TPU) or 5 mm/min (PLA/PETG). Record engineering stress (force / original
cross-section) against strain from an extensometer or gauge marks. Grip displacement overestimates
strain on soft TPU. The last row of the CSV is the break point.

```powershell
python calibrate.py tensile --data my_xy.csv --material TPU_95A --tag myprinter --orientation xy
python calibrate.py tensile --data my_z.csv  --material TPU_95A --tag myprinter --orientation z
```

If you only have force and extension, use columns `force_n,extension_mm` and pass
`--area <mm²> --gauge <mm>`.

> Coupons give **strength** ratios reliably. For **stiffness**, prefer the bend test (1). Coupons have
> different wall/infill proportions from the robot, and TPU's modulus depends on strain rate and on how
> the modulus is read from the curve.

---

## 4. Bond coupons (TPU + PLA/PETG)

Print butt-joint coupons: half TPU, half PLA (or PETG), with the material boundary perpendicular to the
pull direction, using the robot's multi-material settings (same purge, same interface layers). Pull to
failure. Bond strength = break force / bonded area. Make one CSV row per coupon:

```powershell
python calibrate.py interface --data bond_tpu_pla.csv --soft TPU --stiff PLA
```

Until you do this, the TPU–PLA and TPU–PETG bond strengths are **placeholders** (4 and 6 MPa).

---

## 5. Creep hold test (optional)

Calibrates how fast the robot keeps bending under a constant load (`creep_C`).

1. Clamp the robot as for the bend test. Hang a constant weight on the tendon (or hold a constant
   pressure), large enough for a clear bend (about half the usable angle).
2. Read the tip angle about **10 s** after loading. That reading is the reference the material curve
   represents. Read it again at about 1, 5, 10, 30 and 60 min (longer if you can).
3. Enter `time_s, angle_deg` (template: `test_data/templates/creep_hold_template.csv`) in
   **Test-print data → Creep hold test** with the held load, or run
   `python calibrate.py creep --model <file> --data hold.csv --load <N or kPa> --tag <tag>`.

The fit uses the *relative* drift (angle / first angle), so it doesn't matter if the stiffness is not
calibrated yet. Print temperature and room temperature both change creep; test at the temperature you
will use the robot.

## 6. Cycles to failure (optional)

Calibrates the fatigue coefficient at the predicted weakest spot.

1. Cycle a print of the open model between 0 and a fixed peak load. A servo pulling the tendon, or a
   pressure valve, is enough. Count the cycles until it fails (crack visible, or the tip angle drifts
   by more than ~10 %).
2. Enter the peak load and the cycle count in **Test-print data → Fatigue**, or run
   `python calibrate.py fatigue --model <file> --load <peak> --cycles <N> --tag <tag>`.

TPU crack growth scales `fatigue_B`; PLA/PETG stress–life scales `fatigue_sf`. If the predicted weak spot
is a multi-material interface or an anchor, the tool refuses, because those coefficients are not
material properties: improve the joint instead. Choose a peak load that fails in 10³–10⁵ cycles, so the
test finishes in reasonable time and stays in the crack-growth regime.

## Using the calibrated material

```toml
# my_tdcr.toml (next to the sliced file, or edit it in the UI's Settings tab)
[materials]
1 = "TPU_95A@myprinter"   # extruder 1
2 = "PLA"                 # extruder 2
```

`python calibrate.py list` shows every library and calibrated material.

## Self-test

`test_data/examples/` contains synthetic data with known answers. Run the commands above on these files
to check your installation: the bend example should give `modulus_scale` ≈ 0.80 and μ ≈ 0.18.
