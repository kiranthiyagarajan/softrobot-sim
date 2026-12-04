"""
Run the root scripts (app.py, simulate.py, ...) with the project's own virtual environment.

If the checkout has a `.venv` (made by setup.ps1 / setup.sh) and the script was started with some other
Python, the script is re-run with `.venv`'s Python, so the tested package versions are always used and
the system Python's packages don't matter. Set SOFTROBOT_SIM_NO_VENV=1 to turn this off.
Only the standard library may be imported here.
"""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path


def venv_python(root: Path, windowed: bool = False) -> Path:
    v = root / ".venv"
    if os.name == "nt":
        return v / "Scripts" / ("pythonw.exe" if windowed else "python.exe")
    return v / "bin" / "python"


def use_project_venv(script: str, root: Path) -> None:
    if os.environ.get("SOFTROBOT_SIM_NO_VENV"):
        return
    venv = (root / ".venv").resolve()
    if not venv.is_dir() or Path(sys.prefix).resolve() == venv:
        return
    windowed = Path(sys.executable).name.lower() == "pythonw.exe"
    py = venv_python(root, windowed)
    if not py.is_file():
        return
    env = {**os.environ, "SOFTROBOT_SIM_NO_VENV": "1"}       # never loop
    proc = subprocess.Popen([str(py), str(Path(script).resolve()), *sys.argv[1:]], env=env)
    while True:
        try:
            sys.exit(proc.wait())
        except KeyboardInterrupt:                                # Ctrl+C reaches both; let the child finish
            continue
