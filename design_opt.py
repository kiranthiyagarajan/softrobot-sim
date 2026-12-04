"""Inverse design: geometry or print settings that reach a target bend angle, force, stiffness, life.

Thin wrapper kept so that `python design_opt.py ...` works in a source checkout.
The code lives in softrobot_sim.cli_design (installed command: softrobot-design). Run with -h for options.
"""
import sys
from pathlib import Path

from softrobot_sim._bootstrap import use_project_venv

use_project_venv(__file__, Path(__file__).resolve().parent)        # use .venv if setup made one
from softrobot_sim.cli_design import main

if __name__ == "__main__":
    sys.exit(main())
