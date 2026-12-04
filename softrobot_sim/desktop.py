"""
Desktop window and Windows shortcuts.

The UI is the same HTML/JS front end as in browser mode, shown in a native window (pywebview, which
uses the Edge WebView2 runtime built into Windows 10/11; WebKit on macOS, GTK/Qt on Linux). The
simulator still runs a small local server on 127.0.0.1 so the slicer hook and `--watch` can reach it.

    python -m softrobot_sim shortcut            # add "SoftRobot Sim" to the desktop and Start menu
    python -m softrobot_sim shortcut --remove   # take them away again
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

from softrobot_sim import paths

APP_NAME = "SoftRobot Sim"
APP_ID = "SoftRobotSim.App"            # Windows taskbar grouping / icon
ICON = paths.UI / "icon.ico"
WINDOW_OPEN = False                    # this process shows the app window (reported by /api/ping)


def available() -> bool:
    """True if the native window can be used (pywebview installed)."""
    try:
        import webview  # noqa: F401
        return True
    except Exception:  # noqa
        return False


def open_window(url: str, debug: bool = False) -> None:
    """Show the UI at `url` in a native window; returns when the window is closed."""
    import webview
    if os.name == "nt":
        try:                                           # own taskbar button and icon (not python.exe's)
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        except Exception:  # noqa
            pass
    gui = None
    if sys.platform.startswith("linux"):
        gui = _linux_gui()
        if paths.MODE == "frozen":
            integrate_linux_menu()
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True     # reports / docs open in the browser
    win = webview.create_window(APP_NAME, url, width=1480, height=920, min_size=(1000, 640),
                                background_color="#1f1f1f", text_select=True)
    def shown():
        global WINDOW_OPEN
        WINDOW_OPEN = True                     # on screen (not just created): what /api/ping reports
        _dark_title_bar(win)

    win.events.shown += shown
    storage = paths.WORK / "webview"
    storage.mkdir(parents=True, exist_ok=True)
    global WINDOW_OPEN
    try:
        icon = LINUX_ICON if sys.platform.startswith("linux") else ICON     # Qt/GTK want a PNG
        webview.start(gui=gui, private_mode=False, storage_path=str(storage), debug=debug,
                      icon=str(icon) if icon.is_file() else None)
    finally:
        WINDOW_OPEN = False


LINUX_ICON = paths.UI / "icon.png"


def _linux_gui():
    """Qt (bundled in the AppImage) if available, else let pywebview pick GTK."""
    try:
        import qtpy  # noqa: F401
    except Exception:  # noqa
        return None
    if paths.MODE == "frozen":
        # The window only shows this app's own local page (127.0.0.1). Chromium's sandbox needs
        # unprivileged user namespaces, which several distributions (e.g. Ubuntu 24.04+) block for
        # programs outside the package manager, so it would refuse to start inside an AppImage.
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
    return "qt"


def integrate_linux_menu() -> None:
    """AppImage: add SoftRobot Sim to the desktop's application menu (and keep it pointing at the
    AppImage if the file is moved). Nothing outside ~/.local/share is touched."""
    appimage = os.environ.get("APPIMAGE")
    if not appimage:
        return
    try:
        share = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local" / "share")
        icons = share / "icons" / "hicolor" / "256x256" / "apps"
        apps = share / "applications"
        icons.mkdir(parents=True, exist_ok=True)
        apps.mkdir(parents=True, exist_ok=True)
        icon = icons / "softrobot-sim.png"
        if LINUX_ICON.is_file() and not icon.exists():
            icon.write_bytes(LINUX_ICON.read_bytes())
        entry = "\n".join([
            "[Desktop Entry]",
            "Type=Application",
            "Name=SoftRobot Sim",
            "Comment=Design analysis for 3-D printed soft robots",
            f"Exec={_desktop_exec_arg(appimage)} %f",
            "Icon=softrobot-sim",
            "Terminal=false",
            "Categories=Science;Engineering;",
            "StartupWMClass=SoftRobotSim",
        ]) + "\n"
        f = apps / "softrobot-sim.desktop"
        if not f.exists() or f.read_text(encoding="utf-8") != entry:
            f.write_text(entry, encoding="utf-8")
    except Exception:  # noqa - a menu entry is a convenience only
        pass


def _desktop_exec_arg(path: str) -> str:
    """`path` as one quoted argument of a .desktop file's Exec key (Desktop Entry spec): inside the
    quotes escape " ` $ and backslash; then backslashes once more (string value) and % as %%."""
    arg = "".join("\\" + c if c in '"`$\\' else c for c in path)
    return '"' + arg.replace("\\", "\\\\").replace("%", "%%") + '"'


def focus_window(pid) -> bool:
    """Bring the app window of process `pid` to the front (Windows). True if it was found."""
    if os.name != "nt" or not pid:
        return False
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        found = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def each(hwnd, _):
            owner = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
            if owner.value == int(pid) and user32.IsWindowVisible(hwnd):
                buf = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(hwnd, buf, 256)
                if buf.value == APP_NAME:
                    found.append(hwnd)
                    return False
            return True

        user32.EnumWindows(each, 0)
        if not found:
            return False
        hwnd = found[0]
        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, 9)                 # SW_RESTORE
        user32.SetForegroundWindow(hwnd)
        return True
    except Exception:  # noqa
        return False


def _dark_title_bar(win) -> None:
    """Windows 10 (20H1+) / 11: dark title bar to match the app."""
    if os.name != "nt":
        return
    try:
        import ctypes
        hwnd = int(str(win.native.Handle))
        on = ctypes.c_int(1)
        for attr in (20, 19):                      # DWMWA_USE_IMMERSIVE_DARK_MODE (19 on older builds)
            if ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(on), 4) == 0:
                break
    except Exception:  # noqa - purely cosmetic
        pass


# ---------------------------------------------------------------- shortcuts (Windows)
def launch_target():
    """(program, arguments, working folder, icon) that start the desktop app without a console."""
    if paths.MODE == "frozen":
        exe = Path(sys.executable)
        return str(exe), "", str(exe.parent), str(exe)
    py = Path(sys.executable)
    pyw = py.with_name("pythonw.exe")
    prog = pyw if pyw.is_file() else py
    # a source checkout is not installed, so it must start in the checkout to find the package
    workdir = paths.RES if paths.MODE == "source" else paths.WORK
    return str(prog), "-m softrobot_sim app", str(workdir), str(ICON)


_PS_CREATE = r"""
$ErrorActionPreference = 'Stop'
$sh = New-Object -ComObject WScript.Shell
$dirs = @()
if ($env:SRS_DESKTOP -eq '1') { $dirs += [Environment]::GetFolderPath('Desktop') }
if ($env:SRS_START -eq '1') { $dirs += [Environment]::GetFolderPath('Programs') }
foreach ($d in $dirs) {
  $p = Join-Path $d ($env:SRS_NAME + '.lnk')
  $l = $sh.CreateShortcut($p)
  $l.TargetPath = $env:SRS_TARGET
  $l.Arguments = $env:SRS_ARGS
  $l.WorkingDirectory = $env:SRS_WORKDIR
  $l.IconLocation = $env:SRS_ICON + ',0'
  $l.Description = 'Design analysis for 3-D printed soft robots'
  $l.Save()
  Write-Output $p
}
"""

_PS_REMOVE = r"""
foreach ($d in @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('Programs'))) {
  $p = Join-Path $d ($env:SRS_NAME + '.lnk')
  if (Test-Path -LiteralPath $p) { Remove-Item -LiteralPath $p; Write-Output $p }
}
"""


def _powershell(script: str, env: dict) -> list[str]:
    if os.name != "nt":
        raise RuntimeError("shortcuts are created on Windows only (on macOS/Linux run `softrobot-sim`)")
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-Command", script], env={**os.environ, **env, "SRS_NAME": APP_NAME},
                       capture_output=True, text=True, creationflags=flags, timeout=60)
    if r.returncode != 0:
        raise RuntimeError((r.stderr or r.stdout).strip() or "PowerShell failed")
    return [ln.strip() for ln in r.stdout.splitlines() if ln.strip()]


def create_shortcuts(desktop: bool = True, start_menu: bool = True) -> list[str]:
    prog, args, workdir, icon = launch_target()
    return _powershell(_PS_CREATE, {"SRS_TARGET": prog, "SRS_ARGS": args, "SRS_WORKDIR": workdir,
                                    "SRS_ICON": icon, "SRS_DESKTOP": "1" if desktop else "0",
                                    "SRS_START": "1" if start_menu else "0"})


def remove_shortcuts() -> list[str]:
    return _powershell(_PS_REMOVE, {})


def main(argv=None):
    ap = argparse.ArgumentParser(prog="softrobot_sim shortcut",
                                 description="Add SoftRobot Sim to the Windows desktop and Start menu.")
    ap.add_argument("--remove", action="store_true", help="remove the shortcuts")
    ap.add_argument("--no-desktop", action="store_true", help="Start menu only")
    ap.add_argument("--no-start-menu", action="store_true", help="desktop only")
    a = ap.parse_args(argv)
    try:
        done = remove_shortcuts() if a.remove else create_shortcuts(not a.no_desktop, not a.no_start_menu)
    except Exception as e:  # noqa
        print(f"Could not {'remove' if a.remove else 'create'} the shortcuts: {e}")
        return 1
    verb = "Removed" if a.remove else "Created"
    for p in done:
        print(f"{verb} {p}")
    if not done:
        print("Nothing to do.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
