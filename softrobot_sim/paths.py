"""
Where SoftRobot Sim finds its files, for the three ways it can run:

  source     a git checkout / unzipped repository (python app.py): everything in the repository
  installed  pip install softrobot-sim: read-only resources inside the package (softrobot_sim/_res)
  frozen     the desktop downloads (PyInstaller: Windows installer / portable exe, macOS .app,
             Linux AppImage): read-only resources inside the bundle

RES   read-only resources: ui/, data/materials.toml, docs/, validation/, test_data/
WORK  writable workspace: results/, uploads/, data/materials_user.toml and editable copies of
      designs/ and examples/files/. Same as RES in a source checkout; otherwise a per-user folder
      (%LOCALAPPDATA%\\SoftRobotSim on Windows, ~/Library/Application Support/SoftRobotSim on macOS,
      $XDG_DATA_HOME or ~/.local/share/SoftRobotSim on Linux).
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


_MANIFEST = ".bundled_files"           # workspace files that came from the app (one relative path a line)


def ensure_workspace():
    """Outside a source checkout: copy the bundled designs and examples into the writable workspace
    (so their settings files can be edited and templates written next to them). Runs on every start:
    files that a newer version adds are copied too, but a file is never overwritten (the user may have
    edited it) and one the user deleted is not brought back."""
    if WORK == RES:
        return WORK
    try:
        WORK.mkdir(parents=True, exist_ok=True)
        man = WORK / _MANIFEST
        done = set(man.read_text(encoding="utf-8").splitlines()) if man.is_file() else set()
        new = []
        for sub in ("designs", "examples"):
            src = RES / sub
            if not src.is_dir():
                continue
            for f in src.rglob("*"):
                rel = f.relative_to(RES).as_posix()
                if not f.is_file() or "__pycache__" in rel or rel in done:
                    continue
                dst = WORK / rel
                if not dst.exists():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(f, dst)
                new.append(rel)
        if new:
            with open(man, "a", encoding="utf-8") as fh:
                fh.write("".join(r + "\n" for r in new))
    except OSError as e:                              # read-only or full disk: run without the copies
        print(f"could not prepare the workspace {WORK}: {e}")
    return WORK


def resolve_input(p):
    """A path typed on the command line: as given if it exists, else relative to the workspace, so
    `softrobot-simulate designs/tdcr_notched_tpu95.toml` works from any folder after pip install."""
    q = Path(p)
    try:
        if q.exists() or q.is_absolute():
            return q
        ensure_workspace()
        for r in ROOTS:
            if (r / q).exists():
                return r / q
    except OSError:                                   # e.g. a name too long for the file system
        pass
    return q


def describe():
    return f"mode {MODE}; resources {RES}; workspace {WORK}"
