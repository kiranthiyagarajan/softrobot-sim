"""Entry point of the Windows executable: same commands as `python -m softrobot_sim`.

The exe is a windowed program (no console window behind the app). When it is run from a terminal
(`SoftRobotSim.exe simulate ...`), it attaches to that terminal so command output is still shown.
Use `start /wait SoftRobotSim.exe ...` in cmd, or `SoftRobotSim.exe ... | Out-Default` in PowerShell,
if you need the prompt to wait for it.
"""
import os
import sys


def _attach_parent_console():
    if os.name != "nt" or sys.stdout is not None:
        return
    try:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):       # only succeeds when started from a terminal
            sys.stdout = open("CONOUT$", "w", encoding="utf-8", buffering=1)
            sys.stderr = sys.stdout
            sys.stdin = open("CONIN$", encoding="utf-8")
            print()
    except Exception:  # noqa
        pass


_attach_parent_console()
from softrobot_sim.__main__ import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
