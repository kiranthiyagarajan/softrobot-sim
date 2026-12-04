#!/usr/bin/env bash
# CI only: when the AppImage does not open its window, show why (missing libraries of Qt's X11
# plugin, and Qt's own plugin-loading messages). Always exits 1 so ci_run.py repeats the last lines
# as an annotation.
cd "$(dirname "$0")/.."
APP=$(ls dist/SoftRobotSim-*-Linux-x86_64.AppImage | head -1)
rm -rf build/diag && mkdir -p build/diag && cd build/diag
"../../$APP" --appimage-extract >/dev/null 2>&1 || APPIMAGE_EXTRACT_AND_RUN=1 "../../$APP" --appimage-extract >/dev/null
ROOT=squashfs-root/usr/lib/softrobot-sim
QXCB=$(find "$ROOT" -path '*platforms/libqxcb.so' | head -1)
QTLIB=$(dirname "$(find "$ROOT" -name 'libQt6XcbQpa.so.6' | head -1)")
echo "--- libraries Qt's X11 plugin cannot find:"
LD_LIBRARY_PATH="$QTLIB:$ROOT/_internal" ldd "$QXCB" "$QTLIB/libQt6XcbQpa.so.6" | grep "not found" | sort -u
echo "--- Qt plugin loading (last lines):"
QT_DEBUG_PLUGINS=1 timeout 25 xvfb-run -a squashfs-root/AppRun 2>&1 | grep -iv "^qt.core.plugin.factoryloader: checking\|metadata" | tail -n 25
exit 1
