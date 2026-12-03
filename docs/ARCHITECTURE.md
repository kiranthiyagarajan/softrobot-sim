# Architecture (for developers)

SoftRobot Sim is plain Python (NumPy, SciPy, Matplotlib, Pillow) plus a static web front end. There is no
build step and no compiled code. Units throughout are **mm, N, MPa**, density in kg/m³; pressure is
entered in kPa and stored in MPa inside `LoadCase`.

```
 input file ──► geometry/ readers ──► VoxelModel ──► PartModel ──► Rod ──► sweep ──► limits, report, UI
 (.gcode.3mf,     gcode_io, mesh_io,   (fill per      (slices →    (shooting   (analysis,
  .gcode, .3mf,   parametric           extruder,       Sections,    solver)     failure)
  .stl, .toml)                         walls/infill)   voids, Kt,
                                                       gaps)
```

## Pipeline

### 1. Geometry → voxels (`softrobot_sim/geometry/`)
| Module | Role |
|---|---|
| `gcode_io.py` | Parses G-code from Bambu Studio, OrcaSlicer, PrusaSlicer, Cura and generic slicers. Reads moves, extrusion, feature type (wall / infill / support) and the slicer settings block. |
| `mesh_io.py` | Reads STL (ASCII and binary), OBJ, 3MF projects (per-part extruder assignment, including a sliced `.gcode.3mf`), and STEP via optional gmsh. |
| `voxel.py` | `VoxelModel`: per-voxel fill fraction for each extruder, plus a wall/infill classification. `from_gcode` draws every extrusion with its real bead width (from the extruded volume) and separates design holes from infill pores. `from_bodies` voxelises meshes as solid. `export_stl` writes per-material STLs. |
| `parametric.py` | Turns design TOMLs (`designs/*.toml`) into a `VoxelModel` directly, so parametric designs use the same pipeline as sliced files. |
| `virtual_slicer.py` | `reslice(vm, wall_loops, infill_pct, pattern, …)` rebuilds the printed material for other settings: perimeters from every boundary, top/bottom shells, then the infill pattern. Used by the print-settings study. |

`loader.py` is the single entry point (`build(input_path, config_path)`): it finds or writes the part's
`.toml`, voxelises the file and returns a `PartStudy` or a parametric model.

### 2. Voxels → rod model (`part_model.py`)
`PartModel`:
1. Chooses the robot axis (default: the longest dimension) and the base end.
2. Cuts the part into slices (`slice_thickness`, default 0.4 mm).
3. Finds connected 3-D voids and classifies them as tendon lumens (long, thin), pressurised chambers
   (large, closed) or bores.
4. Builds one `Section` per slice from the fill-fraction maps per material.
5. Adds contact fibres for **gaps** that can close (notches, disk spacing, PneuNet gaps). A gap is a
   run of slices recessed on one side. `_gap_closure` assigns each gap slice a closure strain, weighted
   by its compliance, so that the gap closes when the edge shortening *integrated over the gap* equals
   its length (validated in VALIDATION.md, B1).
6. Computes the notch-root / shoulder **Kt** from the measured profile, and finds multi-material
   interfaces, tendon offsets and pressurised areas.
7. Sets the layer-plane normal in body axes from the build direction.

Per-element metadata (`Kt`, `tendon_y`, `interface`, `gap`, …) is carried to the failure checks.

### 3. Sections (`section.py`)
`Section` is a fibre discretisation (grid `ny × nz`) of one cross-section, with any number of materials,
cavities and contact fibres. `finalize()` precomputes the centroid `y_c`, the initial stiffnesses `EA0`
and `EI0`, the mass per length and the cavity area/offset. `resultants(eps0, kappa)` returns the axial
force N, bending moment M and the tangent stiffnesses from the nonlinear material curves.
`ContactGap` fibres carry no load until their strain reaches their closure strain, then they become
stiff.

### 4. Materials (`materials.py`, `data/materials.toml`)
- **TPU (hyperelastic):** uniaxial curve P(e) = (E0 − E∞)·εs·tanh(e/εs) + E∞·e, or a measured table,
  extended to 3-D with the Marlow construction (W depends on I1 only). This gives consistent
  compression and biaxial (membrane) behaviour.
- **PLA / PETG:** bilinear elastic–hardening, symmetric.
- **Print anisotropy:** `kz_strength`, `kz_strain`, `kz_tear`, `layer_Kt`, and `modulus_scale` for
  print quality.
- `get_material("TPU_92A")` interpolates any Shore-A grade. `Material.copy(**changes)` derives
  variants. Calibrated materials `name@tag` live in `data/materials_user.toml` and override the
  library.
- `get_interface(a, b)` returns the bond strength and Kt for multi-material boundaries.

### 5. Rod solver (`rod.py`)
A planar, extensible Kirchhoff (Cosserat) rod:

- Unknowns along s: position (x, y), angle θ, axial strain ε₀ and curvature κ. At each point,
  (ε₀, κ) are found from the section's N and M with `Section.solve(N, M)`.
- **Tendons** are follower loads: N −= F and M += F·y. Capstan friction gives
  F(s) = F_in·exp(−μ·wrap(s)).
- **Pressure** is also a follower load: N += p·A_cav and M −= p·A_cav·y_cav.
- **Tip force / moment and gravity** are applied in global coordinates. The internal force is known in
  closed form, so the only unknown is the **base moment**: a 1-D shooting problem, bracketed and
  solved with `scipy.optimize.brentq`. A warm start from the previous load step makes sweeps fast.
- `Rod.solve(LoadCase)` returns a `RodSolution` with `s, x, y, theta, eps0, kappa`, the tendon force,
  the tip angle and an `ok`/`message` pair.

### 6. Sweeps, limits and failure (`analysis.py`, `failure.py`, `pneumatic.py`)
- `run_sweep` solves a list of load values and evaluates every step.
- `failure.evaluate(rod, sol, ctx)` checks the outer fibres of every material at every integration
  point for: rupture, layer separation (stress normal to the layer planes × `layer_Kt`), tearing
  (Rivlin–Thomas, T = 2kWc), interlayer shear, debond and tendon cutting. Geometric Kt uses Neuber's
  rule on the nonlinear curve. **Utilisation = demand / capacity**, and ≥ 1 means failure.
- `contact_state` reports gap closure (integrated per gap).
- `pneumatic.PneumaticAnalysis` adds chamber-wall checks: membrane ballooning, wall rupture, wall and
  corner layer separation, strain-limiting-layer debond and PneuNet wall contact.
- `find_limits` returns the first failure, the gap-closure load and the actuator limit. The governing
  one sets the **maximum usable angle**.

### 7. Outputs
- `report.py` writes a Markdown report with dark-theme figures to `results/<part>/`.
- `print_study.py` runs the print-settings study (virtual re-slices → sweeps → comparison table).
- `calibrate.py` (package and CLI) fits tensile, bending, failure and interface calibrations, writing
  to `data/materials_user.toml`.

## Desktop UI

`app.py` is a `ThreadingHTTPServer` on port 8765 that serves `ui/` (static HTML, CSS and JS, with
Three.js r128 and Chart.js from CDNs) and a JSON API backed by `softrobot_sim/server_api.py:Session`.
Long tasks run as a single background `Job`; the front end polls `/api/job` for log lines and progress.

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/files` | example parts, uploads, designs |
| POST | `/api/upload` | upload a file (raw body, `X-Filename` header) |
| POST | `/api/load` `{path}` | build the model (job) |
| GET | `/api/model` | model info: features, materials, settings, warnings |
| POST | `/api/run` `{max_load, steps}` | load sweep (job) |
| GET | `/api/sweep` | frames (shape, utilisation per slice), limits, curves |
| GET | `/api/section?step&s` | stress/strain map of one cross-section |
| GET | `/api/along?step` | utilisation along the robot |
| POST | `/api/config` `{text}` or `{patch}` | edit the part's TOML |
| GET | `/api/materials` | library and calibrated materials |
| POST | `/api/calibrate/<kind>` | bending, tensile, failure, bond (job) |
| GET/POST | `/api/study`, `/api/study/run`, `/api/study/cancel`, `/api/study/load` | print-settings study |
| POST | `/api/report`, `/api/export_stl` | outputs (job) |
| GET | `/api/job?since=n` | job state, new log lines, progress, result |
| GET | `/api/validation` | headline numbers from `validation/**/results*.json` |

Front-end state lives in four objects in `ui/app.js`: `S` (session/model/sweep), `V` (Three.js
viewport), `P` (charts) and `ST` (print study).

## Extending

- **New material:** add a `[material.NAME]` block to `data/materials.toml`. Hyperelastic needs
  `E0, E_inf, eps_soft`; elastoplastic needs `E, yield_stress, hardening`. Add strengths and the
  `kz_*` factors.
- **New failure mode:** add it to `MODES` / `MODE_LABEL` in `failure.py`, compute its utilisation in
  `evaluate()`, and add a colour in `report.MODE_COLORS` (and `ui/app.js` if needed).
- **New file format:** return a `VoxelModel` (via `voxel.from_bodies` for meshes) and register the
  extension in `geometry/mesh_io.read_any`.
- **New parametric robot:** add a generator to `geometry/parametric.py` and a `designs/*.toml`.
- **New infill pattern:** add a mask in `virtual_slicer.pattern_mask` and a load-bearing efficiency in
  `infill.efficiency`.

After any change to mechanics, run the verification scripts (see [CONTRIBUTING.md](../CONTRIBUTING.md)).
