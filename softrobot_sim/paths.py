"""
Where SoftRobot Sim finds its files, for the three ways it can run:

  source     a git checkout / unzipped repository (python app.py): everything in the repository
  installed  pip install softrobot-sim: read-only resources inside the package (softrobot_sim/_res)
  frozen     the one-file Windows .exe (PyInstaller): read-only resources in the unpacked bundle

RES   read-only resources: ui/, data/materials.toml, docs/, validation/, test_data/
WORK  writable workspace: results/, uploads/, data/materials_user.toml and editable copies of
      designs/ and examples/files/. Same as RES in a source checkout; otherwise a per-user folder
      (%LOCALAPPDATA%\\SoftRobotSim on Windows, ~/.local/share/SoftRobotSim elsewhere).
      Override with the environment variable SOFTROBOT_SIM_HOME.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

PKG = Path(__file__).resolve().parent

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    MODE, RES = "frozen", Path(sys._MEIPASS)
elif (PKG / "_res" / "ui" / "index.html").exists():
    MODE, RES = "installed", PKG / "_res"
else:
    MODE, RES = "source", PKG.parent


def _work_dir():
    env = os.environ.get("SOFTROBOT_SIM_HOME")
    if env:
        return Path(env).expanduser().resolve()
    if MODE == "source":
        return RES
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "SoftRobotSim"
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_DATA_HOME") or (Path.home() / ".local" / "share")
    return Path(base) / "SoftRobotSim"


# Store fully resolved paths. Windows can show one folder under different names (8.3 short names such
# as C:/Users/MYPC~1/..., which is where the exe unpacks; redirected or virtualised AppData), while
# Path.resolve() on a file always returns the long, real name. Comparing that with an unresolved root
# would wrongly reject files inside it.
RES = RES.resolve()
WORK = _work_dir()
if WORK != RES:
    try:
        WORK.mkdir(parents=True, exist_ok=True)        # exists before resolving: the real location
    except OSError:
        pass
WORK = WORK.resolve()

UI = RES / "ui"
DATA = RES / "data"
LIB_FILE = DATA / "materials.toml"
DOCS = RES / "docs"
VALIDATION = RES / "validation"
TEST_DATA = RES / "test_data"

DESIGNS = WORK / "designs"
EXAMPLES = WORK / "examples" / "files"
UPLOADS = WORK / "uploads"
RESULTS = WORK / "results"
USER_LIB_FILE = WORK / "data" / "materials_user.toml"

ROOTS = [WORK] if WORK == RES else [WORK, RES]       # folders the web UI may read from


def ensure_workspace():
    """First run outside a source checkout: copy the bundled designs and examples into the writable
    workspace (so their settings files can be edited and templates written next to them)."""
    if WORK == RES:
        return WORK
    WORK.mkdir(parents=True, exist_ok=True)
    for sub in ("designs", "examples"):
        src, dst = RES / sub, WORK / sub
        if src.exists() and not dst.exists():
            shutil.copytree(src, dst)
    return WORK


def resolve_input(p):
    """A path typed on the command line: as given if it exists, else relative to the workspace, so
    `softrobot-simulate designs/tdcr_notched_tpu95.toml` works from any folder after pip install."""
    q = Path(p)
    if q.exists() or q.is_absolute():
        return q
    ensure_workspace()
    for r in ROOTS:
        if (r / q).exists():
            return r / q
    return q


def describe():
    return f"mode {MODE}; resources {RES}; workspace {WORK}"
