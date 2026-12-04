"""
Slicer post-processing hook: every time you slice, the G-code is sent to SoftRobot Sim and simulated.

The hook NEVER changes the G-code and always exits with code 0, so it cannot break slicing or
printing. It copies the file into the simulator's uploads/ folder (keeping the part's settings file
<name>.toml between re-slices) and tells the running app (python app.py) to load and simulate it.
If the app is not running, the file is still copied; with --launch the app is started.

Setup (the slicer appends the path of the G-code file to the command):

  OrcaSlicer       Process > Others > Post-processing Scripts
  Bambu Studio     Process > Others > Post-processing Scripts   (show Advanced settings)
  PrusaSlicer      Print Settings > Output options > Post-processing scripts

  Command (one line; the slicer appends the G-code path itself):
    pip install      softrobot-slicer-hook --launch
    Windows .exe     "C:\\Path\\to\\SoftRobotSim.exe" hook --launch
    source checkout  "C:\\Path\\to\\python.exe" "C:\\Path\\to\\softrobot-sim\\tools\\slicer_postprocess.py" --launch

  Options
    --name tdcr_v3.gcode   fixed file name in uploads/ (default: the slicer's output name, else
                           slicer_latest.gcode) - the settings file uploads/<name>.toml is reused
    --config my.toml       settings to use the first time (type, clamp, tendons; see USER_GUIDE)
    --url URL              where the app runs (default http://127.0.0.1:8765)
    --launch               start the app (and open the browser) if it is not running
    --log FILE             append a line per run to FILE (default: slicer_hook.log in the workspace)

Notes
  * Bambu Studio and OrcaSlicer run post-processing scripts when the plate is exported or sent to the
    printer. The file they pass is plain G-code (not .gcode.3mf); the simulator reads Bambu/Orca/Prusa
    G-code, including the extruder-to-filament mapping in its header.
  * OrcaSlicer and PrusaSlicer pass the final file name in SLIC3R_PP_OUTPUT_NAME; it is used as the
    name in uploads/ so each part keeps its own settings.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

try:                                       # as part of the package (pip / exe / python -m softrobot_sim hook)
    from softrobot_sim import paths as _paths
except ImportError:                        # run as a plain script from tools/
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from softrobot_sim import paths as _paths
ROOT = _paths.WORK
UPLOADS = _paths.UPLOADS
EXT = (".gcode", ".gco", ".g", ".bgcode", ".3mf", ".stl", ".obj")


def _req(url, data=None, headers=None, timeout=3.0):
    r = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
    with urllib.request.urlopen(r, timeout=timeout) as f:
        return json.loads(f.read().decode("utf-8") or "{}")


def _post_json(url, obj):
    return _req(url, json.dumps(obj).encode("utf-8"), {"Content-Type": "application/json"})


def app_running(base):
    try:
        _req(base + "/api/ping", timeout=1.5)
        return True
    except Exception:  # noqa
        return False


def target_name(src, explicit=None):
    if explicit:
        name = Path(explicit).name
    else:
        out = os.environ.get("SLIC3R_PP_OUTPUT_NAME", "")
        name = Path(out).name if out else Path(src).name
        # slicer temp files (".1234.0.gcode", "tmp123.gcode") -> stable name
        if name.startswith(".") or re.match(r"^(tmp|temp)[\w.-]*$", name, re.I) or not name.lower().endswith(EXT):
            name = "slicer_latest.gcode"
    return re.sub(r"[^A-Za-z0-9_.@ -]", "_", name)


def config_name(gcode_name):
    stem = gcode_name
    for suf in (".gcode.3mf", ".3mf", ".gcode", ".stl", ".obj", ".gco", ".g", ".bgcode"):
        if stem.lower().endswith(suf):
            return stem[: -len(suf)] + ".toml"
    return stem + ".toml"


def run(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("gcode", help="file passed by the slicer")
    ap.add_argument("--name")
    ap.add_argument("--config")
    ap.add_argument("--url", default="http://127.0.0.1:8765")
    ap.add_argument("--launch", action="store_true")
    ap.add_argument("--log", default=str(_paths.WORK / "slicer_hook.log"))
    a, _unknown = ap.parse_known_args(argv)      # tolerate extra arguments some slicers append
    base = a.url.rstrip("/")
    src = Path(a.gcode)
    name = target_name(src, a.name)
    data = src.read_bytes()                       # read only - the slicer's file is never modified

    UPLOADS.mkdir(exist_ok=True)
    dst = UPLOADS / name
    dst.write_bytes(data)
    cfg = UPLOADS / config_name(name)
    if a.config and not cfg.exists():
        cfg.write_bytes(Path(a.config).read_bytes())
    rel = dst.relative_to(ROOT).as_posix()            # path as the app sees it

    if app_running(base):
        _post_json(base + "/api/inbox", {"path": rel, "source": "slicer"})
        return f"sent {name} ({len(data) / 1024:.0f} kB) to {base}"
    if a.launch:
        flags = 0
        if os.name == "nt":
            flags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
        port = base.rsplit(":", 1)[-1].split("/")[0] if base.count(":") >= 2 else "8765"
        if _paths.MODE == "frozen":                       # SoftRobotSim.exe app ...
            cmd = [sys.executable, "app"]
        else:
            cmd = [sys.executable, "-m", "softrobot_sim", "app"]
        cwd = _paths.RES if _paths.MODE == "source" else _paths.WORK
        subprocess.Popen(cmd + ["--port", port, "--open", str(dst)], cwd=str(cwd),
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=flags, close_fds=True)
        return f"copied {name}; started the app on port {port}"
    return f"copied {name} to {UPLOADS} (app not running; start it with: softrobot-sim --open {rel})"


def main(argv=None):
    a_log = None
    try:
        args = sys.argv[1:] if argv is None else argv
        if "--log" in args:
            a_log = args[args.index("--log") + 1]
        msg = run(argv)
        code = "ok"
    except Exception as e:  # noqa - never fail the slicer
        msg, code = f"{type(e).__name__}: {e}", "error"
    line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} [{code}] {msg}"
    print("SoftRobot Sim hook: " + line)
    try:
        _paths.WORK.mkdir(parents=True, exist_ok=True)
        with open(a_log or (_paths.WORK / "slicer_hook.log"), "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:  # noqa
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
