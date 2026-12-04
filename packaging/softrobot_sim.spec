# PyInstaller spec: one-file Windows executable  ->  dist/SoftRobotSim.exe
#   pyinstaller --noconfirm --clean packaging/softrobot_sim.spec      (see packaging/build_windows.ps1)
#
# Double-click the exe to open the app window. `SoftRobotSim.exe shortcut` adds it to the desktop and
# Start menu. It also runs the other commands from a terminal:
#   SoftRobotSim.exe simulate designs/tdcr_notched_tpu95.toml
#   SoftRobotSim.exe design designs/tdcr_notched_tpu95.toml --target-angle 120 --max-force 15
#   SoftRobotSim.exe hook <gcode> --launch          (slicer post-processing hook)
# Writable files (results, uploads, calibrated materials, copies of designs/examples) go to
# %LOCALAPPDATA%\SoftRobotSim.
from pathlib import Path

root = Path(SPECPATH).parent
examples = [(str(p), "examples/files") for p in (root / "examples" / "files").iterdir()
            if p.is_file() and p.name != "coli_tdcr_h2d.gcode.3mf"]          # 26 MB: download separately
datas = [
    (str(root / "ui"), "ui"),
    (str(root / "data" / "materials.toml"), "data"),
    (str(root / "docs"), "docs"),
    (str(root / "validation"), "validation"),
    (str(root / "test_data"), "test_data"),
    (str(root / "designs"), "designs"),
] + examples

hidden = ["softrobot_sim.webapp", "softrobot_sim.cli_simulate", "softrobot_sim.cli_calibrate",
          "softrobot_sim.cli_design", "softrobot_sim.slicer_hook", "softrobot_sim.desktop",
          "matplotlib.backends.backend_agg", "webview", "webview.platforms.winforms",
          "webview.platforms.edgechromium", "clr"]

a = Analysis(
    [str(root / "packaging" / "exe_entry.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=hidden,
    excludes=["tkinter", "PyQt5", "PyQt6", "PySide2", "PySide6", "IPython", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="SoftRobotSim",
    console=False,           # a windowed app; run from a terminal, it prints to that terminal
    icon=str(root / "ui" / "icon.ico"),
    upx=False,
    runtime_tmpdir=None,
)
