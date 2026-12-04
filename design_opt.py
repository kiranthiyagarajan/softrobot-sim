"""Inverse design: geometry or print settings that reach a target bend angle, force, stiffness, life.

Thin wrapper kept so that `python design_opt.py ...` works in a source checkout.
The code lives in softrobot_sim.cli_design (installed command: softrobot-design). Run with -h for options.
"""
import sys

from softrobot_sim.cli_design import main

if __name__ == "__main__":
    sys.exit(main())
