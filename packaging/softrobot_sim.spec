# PyInstaller spec for every desktop build (run through packaging/build_*.ps1|sh, which set the mode):
#
#   Windows  SRS_ONEFILE=1 -> dist/SoftRobotSim.exe         portable, one file
#            default       -> dist/SoftRobotSim/            folder that the installer (Inno Setup) packs
#   macOS    default       -> dist/SoftRobot Sim.app        packed into a .dmg
#   Linux    default       -> dist/SoftRobotSim/            packed into an AppImage
#
# The app also runs the command-line tools: SoftRobotSim simulate|design|calibrate|hook|shortcut|paths.
# Writable files go to the per-user workspace (see softrobot_sim/paths.py).
import os
import re
import sys
from pathlib import Path

root = Path(SPECPATH).parent
WIN, MAC = sys.platform == "win32", sys.platform == "darwin"
LINUX = sys.platform.startswith("linux")
ONEFILE = os.environ.get("SRS_ONEFILE") == "1"
VERSION = re.search(r'__version__\s*=\s*"([^"]+)"',
                    (root / "softrobot_sim" / "__init__.py").read_text(encoding="utf-8")).group(1)

examples = [(str(p), "examples/files") for p in (root / "examples" / "files").iterdir()
            if p.is_file() and p.name != "coli_tdcr_h2d.gcode.3mf"]          # 26 MB: download separately
datas = [
    (str(root / "ui"), "ui"),
    (str(root / "data" / "materials.toml"), "data"),
    (str(root / "docs"), "docs"),
    (str(root / "validation"), "validation"),
    (str(root / "test_data"), "test_data"),
    (str(root / "designs"), "designs"),
    (str(root / "LICENSE"), "."),
] + examples

hidden = ["softrobot_sim.webapp", "softrobot_sim.cli_simulate", "softrobot_sim.cli_calibrate",
          "softrobot_sim.cli_design", "softrobot_sim.slicer_hook", "softrobot_sim.desktop",
          "matplotlib.backends.backend_agg", "webview"]
excludes = ["tkinter", "IPython", "pytest", "PyQt5", "PyQt6", "PySide2"]
if WIN:
    hidden += ["webview.platforms.winforms", "webview.platforms.edgechromium", "clr"]
    excludes += ["PySide6", "qtpy"]
elif MAC:
    hidden += ["webview.platforms.cocoa"]
    excludes += ["PySide6", "qtpy"]
else:                                   # Linux: Qt WebEngine is bundled, so no GTK/WebKit is needed
    hidden += ["webview.platforms.qt", "qtpy", "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineCore",
               "PySide6.QtWebChannel", "PySide6.QtNetwork", "PySide6.QtPrintSupport"]

a = Analysis(
    [str(root / "packaging" / "exe_entry.py")],
    pathex=[str(root)],
    datas=datas,
    hiddenimports=hidden,
    excludes=excludes,
    noarchive=False,
)
pyz = PYZ(a.pure)
icon = str(root / "ui" / "icon.ico") if WIN else (str(root / "packaging" / "icons" / "icon.icns") if MAC else None)

if ONEFILE:
    exe = EXE(pyz, a.scripts, a.binaries, a.datas, [], name="SoftRobotSim",
              console=False, icon=icon, upx=False, runtime_tmpdir=None)
else:
    exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="SoftRobotSim",
              console=False, icon=icon, upx=False)
    coll = COLLECT(exe, a.binaries, a.datas, name="SoftRobotSim", upx=False)
    if MAC:
        app = BUNDLE(
            coll,
            name="SoftRobot Sim.app",
            icon=icon,
            bundle_identifier="io.github.kiranthiyagarajan.softrobotsim",
            version=VERSION,
            info_plist={
                "CFBundleName": "SoftRobot Sim",
                "CFBundleDisplayName": "SoftRobot Sim",
                "CFBundleShortVersionString": VERSION,
                "CFBundleVersion": VERSION,
                "NSHighResolutionCapable": True,
                "LSMinimumSystemVersion": "11.0",
                "NSHumanReadableCopyright": "MIT License",
                "LSApplicationCategoryType": "public.app-category.developer-tools",
            },
        )
