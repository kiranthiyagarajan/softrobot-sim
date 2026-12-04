#!/usr/bin/env bash
# Build the macOS download: dist/SoftRobotSim-<version>-macOS-<arm64|x86_64>.dmg
# (the app "SoftRobot Sim.app" with a drag-to-Applications link), for the Mac it is built on.
#
#   bash packaging/build_macos.sh          (Python 3.12+ as python3, or set PYTHON=...)
#
# Builds in its own environment build/venv from requirements-lock.txt plus PyInstaller.
# The app is ad-hoc signed (required to run on Apple Silicon); it is not notarised, so the first launch
# of a downloaded copy needs System Settings > Privacy & Security > Open Anyway (see docs/USER_GUIDE.md).
set -euo pipefail
cd "$(dirname "$0")/.."
PYINSTALLER_VERSION=6.22.3
PY="${PYTHON:-python3}"
VERSION=$("$PY" -c "import re; print(re.search(r'__version__\s*=\s*\"([^\"]+)\"', open('softrobot_sim/__init__.py').read()).group(1))")
ARCH=$(uname -m)

[ -x build/venv/bin/python ] || "$PY" -m venv build/venv
build/venv/bin/python -m pip install --disable-pip-version-check -q --upgrade pip
build/venv/bin/python -m pip install --disable-pip-version-check -q -r requirements-lock.txt "pyinstaller==$PYINSTALLER_VERSION"
build/venv/bin/python -m PyInstaller --noconfirm --clean --log-level WARN packaging/softrobot_sim.spec

APP="dist/SoftRobot Sim.app"
codesign --force --deep --sign - "$APP"          # one consistent ad-hoc signature for the whole bundle
codesign --verify --deep --strict "$APP"

export SOFTROBOT_SIM_HOME="$PWD/build/smoke_home"     # keep the smoke test out of the real workspace
echo "Smoke test ..."
rm -rf build/smoke
"$APP/Contents/MacOS/SoftRobotSim" simulate designs/tdcr_notched_tpu95.toml --steps 4 --quiet --out build/smoke
find build/smoke -name '*.md' | grep -q . || { echo "smoke test failed"; exit 1; }

echo "Packing the disk image ..."
STAGE=build/dmg
rm -rf "$STAGE" && mkdir -p "$STAGE"
cp -R "$APP" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
DMG="dist/SoftRobotSim-$VERSION-macOS-$ARCH.dmg"
rm -f "$DMG"
hdiutil create -volname "SoftRobot Sim" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
ls -lh "$DMG"
