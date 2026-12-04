#!/usr/bin/env bash
# CI only: when the Linux app does not open its window, show why (missing libraries of Qt's X11
# plugin, and Qt's own plugin-loading messages). Uses the AppImage if it was built, else the
# PyInstaller folder. Always exits 1 so ci_run.py repeats the last lines as an annotation.
cd "$(dirname "$0")/.."
REPO=$PWD
APP=$(ls dist/SoftRobotSim-*-Linux-x86_64.AppImage 2>/dev/null | head -n 1)
if [ -n "$APP" ]; then
  rm -rf build/diag && mkdir -p build/diag && cd build/diag
  APPIMAGE_EXTRACT_AND_RUN=1 "$REPO/$APP" --appimage-extract >/dev/null 2>&1
  ROOT=$PWD/squashfs-root/usr/lib/softrobot-sim
  RUN=$PWD/squashfs-root/AppRun
else
  echo "(no AppImage was built: looking at dist/SoftRobotSim)"
  ROOT=$REPO/dist/SoftRobotSim
  RUN=$ROOT/SoftRobotSim
fi
[ -d "$ROOT" ] || { echo "nothing to diagnose: $ROOT is missing"; exit 1; }
QXCB=$(find "$ROOT" -path '*platforms/libqxcb.so' | head -n 1)
QXPA=$(find "$ROOT" -name 'libQt6XcbQpa.so*' | head -n 1)
echo "--- plugin: ${QXCB:-MISSING}; libQt6XcbQpa: ${QXPA:-MISSING}"
echo "--- xcb/xkb libraries in the bundle:" $(find "$ROOT" -name 'libxcb*' -o -name 'libxkb*' | xargs -r -n1 basename | sort -u)
if [ -n "$QXCB" ]; then
  QTLIB=$(dirname "${QXPA:-$QXCB}")
  echo "--- libraries Qt's X11 plugin cannot find:"
  LD_LIBRARY_PATH="$QTLIB:$ROOT/_internal" ldd "$QXCB" ${QXPA:+"$QXPA"} | grep "not found" | sort -u
fi
echo "--- Qt plugin loading (last lines):"
QT_DEBUG_PLUGINS=1 timeout 25 xvfb-run -a "$RUN" 2>&1 | grep -v "checking directory\|looking at\|metadata\|IID\|MetaData\|className\|Keys\|^ *[{}\]\[]" | tail -n 25
exit 1
