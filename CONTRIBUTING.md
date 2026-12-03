# Contributing

Contributions are welcome: new robot types, file readers, failure modes, materials, measured validation
data, and UI improvements.

## Setup

```powershell
git clone https://github.com/kiranthiyagarajan/softrobot-sim.git
cd softrobot-sim
python -m pip install -r requirements.txt
python -m pip install pyelastica      # optional, only for validation C
python app.py
```

There is no build step. Edit `ui/*.js|css|html` and reload the browser. Restart `app.py` after Python
changes. Read [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) first: it maps the pipeline to the modules.

## Before opening a pull request

Run the checks that cover what you changed:

```powershell
python validation/verify_analytic.py          # solver/sections/materials; must stay 25/25 (~10 s)
python validation/validate_gallup.py          # printed TPU cantilevers (~5 s)
python validation/validate_coli.py            # full sliced-file pipeline (~4 min)
python simulate.py designs/tdcr_notched_tpu95.toml --quiet
python simulate.py designs/pneunet_tpu85_pla.toml --quiet
```

- **Mechanics changes** (`rod.py`, `section.py`, `materials.py`, `part_model.py`, `analysis.py`,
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
