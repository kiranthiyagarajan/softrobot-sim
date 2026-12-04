"""Simulate a 3D-printed TPU continuum robot: load sweep, failure limits, fatigue, report.

Thin wrapper kept so that `python simulate.py ...` works in a source checkout.
The code lives in softrobot_sim.cli_simulate (installed command: softrobot-simulate). Run with -h for options.
"""
import sys

from softrobot_sim.cli_simulate import main

if __name__ == "__main__":
    sys.exit(main())
