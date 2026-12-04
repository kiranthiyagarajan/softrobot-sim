# Contributing

Contributions are welcome: new robot types, file readers, failure modes, materials, measured validation
data, and UI improvements.

## Setup

```powershell
git clone https://github.com/kiranthiyagarajan/softrobot-sim.git
cd softrobot-sim
.\setup.ps1                           # or setup.cmd / sh setup.sh: .venv with the locked versions
.\.venv\Scripts\python -m pip install pyelastica      # optional, only for validation C
python app.py                          # runs with .venv automatically
```

**Dependencies.** `requirements-lock.txt` is the tested set (setup scripts, CI, the exe);
`requirements.txt` and `pyproject.toml` hold the supported ranges, and `requirements-min.txt` the lower
bounds. To move to newer versions: make a fresh venv, `pip install --upgrade -r requirements.txt`, run
the checks below, then copy `pip freeze` into `requirements-lock.txt` (keep the Windows-only markers).
If you need a newer feature of a library, raise its lower bound in all three files.

There is no build step. Edit `ui/*.js|css|html` and reload (`python app.py --browser` is easiest while
developing the UI: reload with F5; the app window has developer tools with `--debug`). Keep third-party
files in `ui/vendor/` (no CDN links, so the app stays offline-capable) and list them in
`ui/vendor/LICENSES.md`. Restart `app.py` after Python
changes. Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) first: it maps the pipeline to the modules.

## Before opening a pull request

Run the checks that cover what you changed:

```powershell
python validation/verify_analytic.py          # solver/sections/materials; must stay 38/38 (~1 min)
python validation/validate_gallup.py          # printed TPU cantilevers (~5 s)
python validation/validate_coli.py            # full sliced-file pipeline (~4 min)
python simulate.py designs/tdcr_notched_tpu95.toml --quiet
python simulate.py designs/pneunet_tpu85_pla.toml --quiet
python simulate.py designs/tdcr3d_two_segment.toml --steps 6 --quiet --direction 30
```

The same checks (minus CoLI) run on GitHub Actions for every push and pull request
(`.github/workflows/build.yml`): locked versions on Windows, macOS and Linux, oldest versions on
Python 3.11, newest versions (allowed to fail, as an early warning), plus the wheel and exe builds.
Avoid NumPy/SciPy functions marked deprecated: the newest-versions job is where their removal shows
up first. Code lives in `softrobot_sim/`; the root scripts are thin wrappers.
Build paths from `softrobot_sim.paths` (never from `__file__`), so the pip package and the exe keep
working.

- **Mechanics changes** (`rod.py`, `rod3d.py`, `section.py`, `materials.py`, `part_model.py`, `analysis.py`,
  `failure.py`): the analytic suite must pass, and CoLI must stay within ±10 % stiffness and ±1° contact
  angle. If a validation number changes, update [docs/VALIDATION.md](docs/VALIDATION.md) in the same PR
  and say why it changed.
- **Readers / voxelisation**: open every file in `examples/files/` in the app.
- **UI**: check the empty state, loading a sliced file, playback, the inspector, a calibration and the
  print-settings study, with no errors in the browser console.

## Adding validation data

Measured data from printed soft robots is the most valuable contribution, especially **failure loads**,
which are not yet validated. Add a script `validation/validate_<name>.py` that:
1. states the source (paper / DOI / license) at the top,
2. builds the model from the published geometry or file,
3. writes `validation/<name>/results.json` and a figure,
4. prints the comparison.

Then add a section to `docs/VALIDATION.md`. Only include data you are allowed to redistribute.

## Style

- Units: mm, N, MPa. Pressure is in kPa at the user level and MPa inside `LoadCase`.
- Keep dependencies minimal (NumPy, SciPy, Matplotlib, Pillow). Optional extras must be imported
  inside the function that needs them.
- Keep functions short, docstrings explain *why*, and comments explain non-obvious physics.
- Use clear commit messages in the imperative mood ("Add honeycomb infill efficiency").
