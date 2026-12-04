"""SoftRobot Sim - desktop-style UI in your browser (python app.py).

Thin wrapper kept so that `python app.py ...` works in a source checkout.
The code lives in softrobot_sim.webapp (installed command: softrobot-sim). Run with -h for options.
"""
import sys

from softrobot_sim.webapp import main

if __name__ == "__main__":
    sys.exit(main())
