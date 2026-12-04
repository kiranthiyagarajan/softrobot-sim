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
- **Material packs (`packs.py`):** shareable TOML files in `<workspace>/data/packs/` with `[pack]`,
  `[material."X"]` (may use `based_on`), `[interface."A-B"]` and `[process.key]`. `load_library`
  merges layers in order: built-in library → packs (file-name order) → user calibrations, all through
  `packs.merge_layer`, which resolves `based_on` against earlier layers, the same layer or the
  `TPU_<n>A` pattern. `packs.check` validates a pack before `install` writes it (errors refuse,
  warnings are reported); `export` writes self-contained packs. Packs are data only and cannot
  replace a built-in process. `tomlw.py` is the small TOML writer used by `export` and calibration.

### 4b. Tendons (`tendons.py`, `part3d.py`, `tdcr3d.py`)
`[[tendon]]` tables (design files and part settings) are parsed by `tendons.parse` into `TendonDef`s
(position in the editor frame, anchor arc length, max force, friction, pretension, knot). Tendons with
the same anchor form a segment (`tendons.segments`). `tdcr3d.Multi3D` holds everything that does not
depend on where the sections come from: nnls actuation per segment, load cases (`Tendon3D` with
`s_end`), per-tendon anchor checks, sweeps, tip stiffness and the workspace map. `TDCR3DModel` builds
sections from a design (`[[segments]]` and/or `[[tendon]]`); `part3d.Part3DModel` wraps a `PartModel`
and gives a hole-following tendon its position in every slice (`el.meta["tendon_yz"]`). Positions
are stored in the part's slice-plane axes and turned into the section frame with `pm.b`; user
directions are converted with `dir_offset`. `part3d.build_part_models` returns the 3-D model when a
part has `[[tendon]]` tables (loader, registry and server use it). `tendons.replace_blocks` rewrites
only the `[[tendon]]` (and `[[segments]]`) tables of a TOML file, keeping comments.

### 4a. Robot types and processes (`registry.py`)
`RobotType` describes a robot family: its label, actuation and load unit (`load_sign`,
`config_section`, `max_load_key`), how a design TOML is built (`from_design`) and whether sliced files
and meshes go through the part pipeline (`part_pipeline`). `loader.build` dispatches on
`registry.robot_type(d["type"])`; `part_model`, `part_study`, `print_study`, `calibrate` and the server
read labels and load handling from `pm.robot`, not from `if type == ...` branches. Built-in types:
`tdcr`, `tdcr3d`, `pneumatic`.
`Process` describes how the part is made: `set` and `scale` change material fields
(`Process.apply(mat)` returns a copy). Built-ins: `fdm` (no change) and `cast` (all `kz_*` factors
and `layer_Kt` = 1, i.e. isotropic). Packs may add more. A design picks one with top-level
`process = "..."`; sliced files and meshes with `[part] process`.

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
- `self_contact` reports the robot touching itself: two sections far apart along the robot (arc
  distance > π(ρᵢ+ρⱼ)) whose centres are closer than ρᵢ+ρⱼ, ρ = outer radius of the section. It is
  a limit only; no contact forces are applied.
- `pneumatic.PneumaticAnalysis` adds chamber-wall checks: membrane ballooning, wall rupture, wall and
  corner layer separation, strain-limiting-layer debond and PneuNet wall contact.
- `find_limits` returns the first failure, the gap-closure load, the self-contact load and the
  actuator limit. The governing one sets the **maximum usable angle**.
- Tip stiffness is a finite difference with a probe force scaled to the robot (`rod.probe_force`: about
  0.2 % of the length in deflection on the straight robot), so it stays linear on very soft designs.
- `cli_simulate` writes `report.md` (`report.py`) and `results.json` (key numbers for scripts).

### 7. Spatial rod and multi-segment robots (`rod3d.py`, `tdcr3d.py`)
- **State:** position r, frame R = [d1 d2 d3] (section y along d1, z along d2) and internal force
  and moment. Strains: axial ε₀, bending u1, u2 and twist u3.
- **Kinematics:** r' = (1+ε₀)·d3 and R' = R·û, integrated with a midpoint Rodrigues update.
- **Sections:** `Fibers2D` puts the fibres on a 2-D grid. Fibre strain is e = ε₀ + u1·z − u2·y.
  Newton's method solves (N, m1, m2) for (ε₀, u1, u2); stiff and contact groups are coarsened. Torsion
  is linear, u3 = M3/GJ.
- **Tendons:** `Tendon3D(force, y, z, mu, s_end)`. The force acts as F·(e3 × p); `s_end` lets tendons
  end part-way along the robot, which is how multi-segment robots are built. Capstan friction uses the
  wrap angle.
- **Solver:** shooting on the 3 base-moment unknowns. Newton–Broyden first, then a scipy hybr/lm
  fallback. Loads are ramped over 6 steps when no initial guess is given; if that fails, it restarts
  from the straight shape.
- **Planar view:** `planar_equivalent` rotates every section to its local bending axis (5° bins,
  cached), so `failure.evaluate` (written for planar bending) checks 3-D solutions unchanged.
  `evaluate_3d` adds torsional shear and turns the layer normal for flat prints.
- **Planar-compatible fields:** `Rod3DSolution` exposes `x, y, theta, kappa` (projection onto the
  bending plane), `tip_angle_deg` (unwrapped, equal to the planar angle) and `bend_direction_deg`. So
  reports, limits and the UI handle both solvers.
- **`TDCR3DModel`:** reads `[[segments]]`, cuts every tendon lumen, and turns a (direction, force) per
  segment into tendon forces (NNLS + pretension). `sweep_result` returns an `analysis.SweepResult`.
  `workspace` does Monte-Carlo poses with utilisation, plus payload deflection and stiffness.

### 8. Time and cycles (`fatigue.py`, `creep.py`)
- `failure.evaluate` also returns `fatigue_cycles` per point: Lake–Thomas crack growth from the print
  defect for TPU (closed-form life from the tearing utilisation τ0), Basquin + Goodman for rigid
  plastics and layer separation of rigid parts, bond stress–life for debond. `fatigue.assessment_life`
  adds anchors and chamber walls; `life_curve(steps)` and `load_for_life` work on any sweep.
- `creep.crept(materials, t)` temporarily scales each material's `modulus_scale` by J(t_ref)/J(t)
  (log-time law, `creep_C` per decade). `creep_response` re-solves at a held load for each hold time.
  `fit_creep_C` fits C to a hold test.

### 9. Inverse design (`inverse_design.py`)
- `score(metrics, targets)` returns (feasible, violation, objective). The targets are angle, max load,
  safety factor, stiffness and life.
- `optimize_geometry` searches design-TOML paths (`notches.depth`, `disks.pitch`, …) with
  Latin-hypercube samples, then Nelder–Mead on a penalised objective. Evaluations are cached, and
  dependent dimensions are kept printable.
- `optimize_print` ranks print-settings-study variants with the same scorer.

### 9b. Progress and parallel runs (`progress.py`, `parallel.py`)
- `progress.update(fraction, label)` reports progress from inside loops (load steps, voxelised
  layers, cross-sections, G-code lines, workspace poses, study variants). Callers give each part of a
  task its share of the bar with `progress.stage(lo, hi, label)`, give each item of a loop its own share
  with `progress.each(items)`, and mark steps of unknown length with `indeterminate=True`. The fraction
  only moves forward. Nothing is computed unless a listener is set: the app's `Job` (shown as the
  progress card and the status-bar strip) or `progress.terminal()` (a bar on stderr for the command line,
  only when stderr is a terminal).
- `parallel.map_items(fn, items, context, setup)` runs independent items in worker processes
  (`spawn`), each building its context once from `setup` (usually `parallel.rebuild_model(path)`:
  rebuilding is cheaper than sending a large model). Used by the workspace map, the Latin-hypercube
  samples of the geometry search and the print-settings study. Every item runs the same code on the
  same inputs as in a serial run, so results are identical. `SOFTROBOT_SIM_WORKERS` sets the number of
  workers (1 = off); if workers cannot be started the items run in the calling process. The frozen
  exe calls `multiprocessing.freeze_support()` first (`packaging/exe_entry.py`).
- Load sweeps stay serial: each step starts from the previous solution.

### 10. Outputs
- `report.py` writes a Markdown report with dark-theme figures to `results/<part>/`.
- `print_study.py` runs the print-settings study (virtual re-slices → sweeps → comparison table).
- `calibrate.py` fits tensile, bending, failure, interface, creep and fatigue calibrations, writing to
  `materials_user.toml`.
- `slicer_hook.py` is the slicer post-processing hook: it copies the file into uploads and POSTs
  `/api/inbox`.

### 11. Packaging (`paths.py`, `__main__.py`, `pyproject.toml`, `packaging/`)
- **`paths.MODE`:** `source` (checkout), `installed` (pip; resources in `softrobot_sim/_res`, mapped
  from the top-level folders by `pyproject.toml`), or `frozen` (PyInstaller; resources in
  `sys._MEIPASS`).
- **`paths.RES` vs `paths.WORK`:** `RES` holds the read-only resources. `WORK` is the writable
  workspace (the checkout itself, or `%LOCALAPPDATA%\SoftRobotSim`). On first run `ensure_workspace()`
  copies designs and examples into it. Always build paths from these, never from `__file__`.
- **Entry points:** the CLI code lives in `softrobot_sim/webapp.py`, `cli_simulate.py`,
  `cli_calibrate.py`, `cli_design.py` and `slicer_hook.py`. `python -m softrobot_sim <command>` and the
  exe dispatch to them. The root `app.py`, `simulate.py` etc. are thin wrappers; they first call
  `_bootstrap.use_project_venv`, which re-runs the script with the checkout's `.venv` Python when one
  exists (standard library only, guarded against loops by `SOFTROBOT_SIM_NO_VENV`).
- **Dependencies:** three files. `requirements-lock.txt` is the exact tested set; the setup scripts
  (`setup.ps1`/`setup.cmd`/`setup.sh`), CI and the exe build all install it. `requirements.txt` and
  `pyproject.toml` hold the supported ranges; `requirements-min.txt` pins their lower bounds. CI tests
  the lock on Windows, macOS and Linux, the minima on Python 3.11 and the newest releases (allowed to
  fail) on 3.13/3.14.
- **Desktop downloads** (`packaging/`): one PyInstaller spec (`softrobot_sim.spec`) builds a folder
  app per OS (and the one-file portable exe on Windows); `windows/SoftRobotSim.iss` (Inno Setup) turns
  the folder into a per-user installer, `build_macos.sh` wraps the `.app` (ad-hoc signed) in a `.dmg`,
  `build_linux.sh` wraps the folder plus bundled Qt WebEngine (PySide6, LGPL) in an AppImage. On Linux
  the window uses pywebview's Qt backend with Chromium's sandbox off (local page only; the sandbox
  needs user namespaces that AppImages often don't get), and the AppImage adds a menu entry under
  `~/.local/share`. `updates.py` asks the GitHub releases API once per start and the UI shows a link.
  CI (`build.yml`) builds every download, installs/starts each one with `ci_gui_check.py` (window
  open, example simulated through the inbox), and attaches them to the release on a `v*` tag.
- **Paths are stored resolved** (`RES.resolve()`, `WORK.resolve()`): Windows can show one folder
  under several names (8.3 short names such as the exe's unpack folder, redirected AppData), and
  `safe_path` / `rel` compare resolved file paths against these roots.

## Desktop UI

`softrobot_sim/webapp.py` (`app.py`) is a `ThreadingHTTPServer` on 127.0.0.1:8765 that serves `ui/`
(static HTML, CSS and JS; Three.js r128, Chart.js 4.4.0 and the Roboto fonts are bundled in `ui/vendor/`,
see its `LICENSES.md`) and a JSON API backed by `softrobot_sim/server_api.py:Session`.
`softrobot_sim/desktop.py` shows that page in a native window (pywebview → Edge WebView2 on Windows),
running the server on a background thread (pywebview → WebKit on macOS, bundled Qt WebEngine in the
Linux AppImage). Closing the window shuts the server down once no other window or browser tab has
used it for 6 s. On Windows the port is
bound exclusively (`SO_EXCLUSIVEADDRUSE`), and a second launch hands `--open` files to the running app
through `/api/inbox` instead of starting another server. `desktop.py` also writes the Windows
shortcuts (`pythonw.exe -m softrobot_sim app`, or the exe).
The server only answers requests addressed to `localhost`/`127.0.0.1`/`::1` (no DNS rebinding) and
refuses POSTs that carry another site's `Origin`, so web pages open in the user's browser cannot drive
it; the slicer hook and the command line send no `Origin` and are allowed. Script errors in the page
are posted to `/api/clientlog` and end up in the terminal or `app.log`.
Long tasks run as a single background `Job`; the front end polls `/api/job` for log lines, progress
(0–1, or `null` while the current step's length is unknown) and `phase` (what is happening now).

| Method | Endpoint | Purpose |
|---|---|---|
| GET | `/api/files` | example parts, uploads, designs |
| POST | `/api/upload` | upload a file (raw body, `X-Filename` header) |
| POST | `/api/load` `{path}` | build the model (job) |
| GET | `/api/model` | model info: features, materials, settings, warnings |
| POST | `/api/run` `{max_load, steps, opts}` | load sweep (job); `opts` = `{direction, segment, payload}` for 3-D models |
| GET | `/api/sweep` | frames (shape, utilisation per slice), limits, curves |
| GET | `/api/section?step&s` | stress/strain map of one cross-section |
| GET | `/api/along?step` | utilisation along the robot |
| POST | `/api/config` `{text}` or `{patch}` | edit the part's TOML |
| GET | `/api/materials` | library, calibrated and pack materials, installed packs, processes |
| GET | `/api/types` | registered robot types and processes |
| GET | `/api/tendons?s=` | tendon editor: cross-section at s (boxes), detected holes, current tendons, defaults |
| POST | `/api/tendons` `{tendons, defaults}` | write `[[tendon]]` tables (empty list on a part: back to the automatic tendon) |
| GET | `/api/templates` | example designs for File → New design |
| POST | `/api/new_design` `{template, name}` | copy a template to `uploads/<name>.toml` |
| POST | `/api/packs/import` | check and install a pack (raw body, `X-Filename`); 400 with the report if refused |
| POST | `/api/packs/import_path` `{path}` | same, from a file on disk |
| POST | `/api/packs/export` `{materials, name, description, author, version, processes}` | write `results/packs/<name>.toml` |
| POST | `/api/packs/remove` `{name}` | uninstall a pack |
| POST | `/api/calibrate/<kind>` | bending, tensile, failure, interface, creep, fatigue (job) |
| POST | `/api/creep` `{load}` | angle, drift and utilisation after each hold time (job) |
| POST | `/api/workspace` `{samples, payload}` | 3-D workspace and payload map (job) |
| POST | `/api/design`, `/api/design/cancel` | inverse design (job); writes `uploads/<design>_optimized.toml` |
| POST | `/api/inbox` `{path, source}` | a new file from the slicer hook or a watched folder |
| GET | `/api/ping` | inbox version (the UI polls it every 2 s and loads new files), current model, job state, pid, whether the window is shown, platform, UI files served |
| GET | `/api/update` | installed app: the newest GitHub release and whether it is newer (`softrobot_sim/updates.py`) |
| POST | `/api/shortcut` | Windows: desktop and Start-menu shortcuts |
| POST | `/api/clientlog` `{msg}` | a script error from the page, written to the log |
| GET/POST | `/api/study`, `/api/study/run`, `/api/study/cancel`, `/api/study/load` | print-settings study |
| POST | `/api/report`, `/api/export_stl` | outputs (job) |
| GET | `/api/job?since=n` | job state, new log lines, progress, result |
| GET | `/api/validation` | headline numbers from `validation/**/results*.json` |

Front-end state lives in four objects in `ui/app.js`: `S` (session/model/sweep), `V` (Three.js
viewport), `P` (charts) and `ST` (print study). `ui/editors.js` has the tendon editor (`TE`), the
design form shown in the Settings tab (`DSPEC`; `model_info` sends the design as `design`) and
File → New design. Settings on a design analysed through the part pipeline (pneumatic) are written to
its `[simulation.*]` tables.

## Extending

- **New material:** add a `[material.NAME]` block to `data/materials.toml`. Hyperelastic needs
  `E0, E_inf, eps_soft`; elastoplastic needs `E, yield_stress, hardening`. Add strengths and the
  `kz_*` factors.
- **New failure mode:** add it to `MODES` / `MODE_LABEL` in `failure.py`, compute its utilisation in
  `evaluate()`, and add a colour in `report.MODE_COLORS` (and `ui/app.js` if needed).
- **New file format:** return a `VoxelModel` (via `voxel.from_bodies` for meshes) and register the
  extension in `geometry/mesh_io.read_any`.
- **New parametric robot:** add a generator to `geometry/parametric.py` and a `designs/*.toml`.
- **New inverse-design variable:** add its TOML path and bounds in `inverse_design.default_variables`
  (keep dependent dimensions valid in `_apply`).
- **New robot type:** `registry.register_robot_type(RobotType(...))` with a `from_design` builder
  (and `part_pipeline=True` if sliced files apply). The loader, studies, server and UI labels follow.
- **New manufacturing process:** `registry.register_process(Process(...))` in code, or a
  `[process.key]` block in a material pack.
- **New 3-D robot type:** build its `Element` list (sections with all lumens), wrap it in `Rod3D`, and
  return an `analysis.SweepResult` from a sweep. The server, report and UI then work unchanged.
- **New infill pattern:** add a mask in `virtual_slicer.pattern_mask` and a load-bearing efficiency in
  `infill.efficiency`.

After any change to mechanics, run the verification scripts (see [CONTRIBUTING.md](../CONTRIBUTING.md)).
