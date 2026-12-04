#!/usr/bin/env bash
# Build the Linux download: dist/SoftRobotSim-<version>-Linux-x86_64.AppImage
# One file that runs on most distributions (glibc 2.35+, i.e. Ubuntu 22.04 / Debian 12 / Fedora 36 or
# newer). It bundles Python, the libraries and Qt WebEngine for the window, so nothing has to be
# installed. Build on the oldest distribution you want to support (CI uses Ubuntu 22.04).
#
#   bash packaging/build_linux.sh          (Python 3.12+ as python3, or set PYTHON=...)
set -euo pipefail
cd "$(dirname "$0")/.."
PYINSTALLER_VERSION=6.22.3
PYSIDE_VERSION=6.12.1          # Qt for Python, LGPL (the window); PyQt would make the AppImage GPL
QTPY_VERSION=2.4.3
APPIMAGETOOL_VERSION=1.9.1     # its static runtime does not need libfuse2 on the user's PC
PY="${PYTHON:-python3}"
VERSION=$("$PY" -c "import re; print(re.search(r'__version__\s*=\s*\"([^\"]+)\"', open('softrobot_sim/__init__.py').read()).group(1))")

[ -x build/venv/bin/python ] || "$PY" -m venv build/venv
build/venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
build/venv/bin/python -m pip install --disable-pip-version-check -q -r requirements-lock.txt \
  "pyinstaller==$PYINSTALLER_VERSION" "PySide6==$PYSIDE_VERSION" "qtpy==$QTPY_VERSION"
build/venv/bin/python -m PyInstaller --noconfirm --clean --log-level WARN packaging/softrobot_sim.spec

# Qt 6's X11 plugin needs the small xcb helper libraries (libxcb-cursor, -icccm, -image, -keysyms,
# -render-util ...), which many desktops do not have. Copy them next to the Qt libraries (the plugin's
# rpath) so the window opens without the user installing anything. They must be installed on the
# build machine (CI: apt-get install libxcb-cursor0 libxcb-icccm4 libxcb-image0 libxcb-keysyms1
# libxcb-render-util0 libxcb-xinerama0 libxcb-xkb1 libxkbcommon-x11-0 ...).
echo "Bundling the X11 libraries Qt needs ..."
QXPA=$(find dist/SoftRobotSim -name 'libQt6XcbQpa.so*' -type f | head -n 1 || true)
QXCB=$(find dist/SoftRobotSim -path '*platforms/libqxcb.so' | head -n 1 || true)
echo "  plugin: ${QXCB:-not found}; xcb library: ${QXPA:-not found}"
if [ -n "$QXPA" ] && [ -n "$QXCB" ]; then
  QTLIB=$(dirname "$QXPA")
  { ldd "$QXPA" "$QXCB" || true; } | awk '$2 == "=>" && $3 ~ /^\// {print $1, $3}' | sort -u |
    while read -r name path; do
      case "$name" in
        libxcb-*|libxkbcommon*) [ -e "$QTLIB/$name" ] || { cp -L "$path" "$QTLIB/$name"; echo "  + $name"; } ;;
      esac
    done
  MISSING=$({ LD_LIBRARY_PATH="$QTLIB" ldd "$QXPA" "$QXCB" || true; } | awk '/not found/ && $1 !~ /^lib(EGL|GL|GLX|OpenGL|gbm|drm)\./ {print $1}' | sort -u | tr '\n' ' ')
  # (graphics-driver libraries are left out on purpose: they must come from the user's own drivers)
  if [ -n "$MISSING" ]; then     # the start test below shows whether the window still opens
    echo "::warning title=Linux bundle::Qt's X11 plugin needs libraries not installed on the build machine: $MISSING"
  fi
else
  echo "::warning title=Linux bundle::Qt's X11 plugin was not found in the bundle"
fi

export SOFTROBOT_SIM_HOME="$PWD/build/smoke_home"     # keep the smoke tests out of the real workspace
echo "Smoke test (folder build) ..."
rm -rf build/smoke
dist/SoftRobotSim/SoftRobotSim simulate designs/tdcr_notched_tpu95.toml --steps 4 --quiet --out build/smoke
find build/smoke -name '*.md' | grep -q . || { echo "smoke test failed"; exit 1; }

echo "Assembling the AppDir ..."
APPDIR=build/AppDir
rm -rf "$APPDIR"
mkdir -p "$APPDIR/usr/lib/softrobot-sim" "$APPDIR/usr/share/applications" "$APPDIR/usr/share/icons/hicolor/512x512/apps"
cp -a dist/SoftRobotSim/. "$APPDIR/usr/lib/softrobot-sim/"
cp packaging/linux/softrobot-sim.desktop "$APPDIR/softrobot-sim.desktop"
cp packaging/linux/softrobot-sim.desktop "$APPDIR/usr/share/applications/"
cp packaging/icons/softrobot-sim.png "$APPDIR/softrobot-sim.png"
cp packaging/icons/softrobot-sim.png "$APPDIR/usr/share/icons/hicolor/512x512/apps/"
cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/lib/softrobot-sim/SoftRobotSim" "$@"
EOF
chmod +x "$APPDIR/AppRun"

TOOL=build/appimagetool-$APPIMAGETOOL_VERSION
if [ ! -x "$TOOL" ]; then
  curl -fsSL -o "$TOOL" "https://github.com/AppImage/appimagetool/releases/download/$APPIMAGETOOL_VERSION/appimagetool-x86_64.AppImage"
  chmod +x "$TOOL"
fi
OUT="dist/SoftRobotSim-$VERSION-Linux-x86_64.AppImage"
rm -f "$OUT"
ARCH=x86_64 APPIMAGE_EXTRACT_AND_RUN=1 "$TOOL" --no-appstream "$APPDIR" "$OUT"
chmod +x "$OUT"

echo "Smoke test (AppImage) ..."
rm -rf build/smoke2
APPIMAGE_EXTRACT_AND_RUN=1 "$OUT" simulate designs/tdcr_notched_tpu95.toml --steps 4 --quiet --out build/smoke2
find build/smoke2 -name '*.md' | grep -q . || { echo "AppImage smoke test failed"; exit 1; }
ls -lh "$OUT"
