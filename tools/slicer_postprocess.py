"""Slicer post-processing hook: send every sliced file to SoftRobot Sim.

Thin wrapper kept so that `python tools/slicer_postprocess.py ...` works in a source checkout.
The code lives in softrobot_sim.slicer_hook (installed command: softrobot-slicer-hook). Run with -h for options.
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # repository root

from softrobot_sim._bootstrap import use_project_venv  # noqa: E402

use_project_venv(__file__, Path(__file__).resolve().parent.parent)        # use .venv if setup made one
from softrobot_sim.slicer_hook import main

if __name__ == "__main__":
    sys.exit(main())
