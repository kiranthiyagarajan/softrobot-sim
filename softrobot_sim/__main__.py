"""
SoftRobot Sim command dispatcher: python -m softrobot_sim <command> [...]  (also SoftRobotSim.exe <command>)

  app        the desktop app window (default when no command is given; --browser for the web browser)
  simulate   load sweep + report for one file or design
  calibrate  fit materials to test-print data
  design     inverse design (geometry or print settings for a target behaviour)
  hook       slicer post-processing hook (send each sliced file to the app)
  shortcut   add SoftRobot Sim to the Windows desktop and Start menu (--remove to take it away)
  packs      material packs: list, import, check, export, remove; robot types and processes
  paths      show where resources and the writable workspace are

Run "<command> -h" for its options.
"""
from __future__ import annotations

import sys

COMMANDS = {
    "app": ("softrobot_sim.webapp", "main"),
    "simulate": ("softrobot_sim.cli_simulate", "main"),
    "calibrate": ("softrobot_sim.cli_calibrate", "main"),
    "design": ("softrobot_sim.cli_design", "main"),
    "hook": ("softrobot_sim.slicer_hook", "main"),
    "shortcut": ("softrobot_sim.desktop", "main"),
    "packs": ("softrobot_sim.cli_packs", "main"),
}


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] in ("-h", "--help", "help"):
        print(__doc__)
        return 0
    if argv and argv[0] == "paths":
        from softrobot_sim import paths
        print(paths.describe())
        return 0
    if argv and argv[0] in ("--version", "version"):
        from softrobot_sim import __version__
        print(__version__)
        return 0
    cmd = argv.pop(0) if argv and argv[0] in COMMANDS else "app"
    mod, fn = COMMANDS[cmd]
    import importlib
    return importlib.import_module(mod).__dict__[fn](argv)


if __name__ == "__main__":
    sys.exit(main())
