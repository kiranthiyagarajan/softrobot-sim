"""Calibrate materials from test-print data (tensile, bending, failure, bond, creep, fatigue).

Thin wrapper kept so that `python calibrate.py ...` works in a source checkout.
The code lives in softrobot_sim.cli_calibrate (installed command: softrobot-calibrate). Run with -h for options.
"""
import sys

from softrobot_sim.cli_calibrate import main

if __name__ == "__main__":
    sys.exit(main())
