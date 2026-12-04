#!/usr/bin/env sh
# SoftRobot Sim setup for macOS and Linux (source checkout).
#
#   sh setup.sh            (add --recreate to rebuild .venv)
#
# Creates a private Python environment in .venv (nothing is installed into the system Python), installs
# the exact tested package versions from requirements-lock.txt and checks the install.
# Linux: the app window needs GTK or Qt (e.g. `sudo apt install python3-gi gir1.2-webkit2-4.1`, or
# `.venv/bin/pip install "pywebview[qt]"`); without them the app opens in your web browser instead.
set -e
cd "$(dirname "$0")"

if [ "$1" = "--recreate" ] && [ -d .venv ]; then
  echo "Removing the old .venv ..."
  rm -rf .venv
fi

if [ ! -x .venv/bin/python ] || ! .venv/bin/python -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
  rm -rf .venv
  PY=""
  for c in python3.14 python3.13 python3.12 python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      PY="$c"; break
    fi
  done
  if [ -z "$PY" ]; then
    echo "Python 3.12 or newer is needed (python.org, Homebrew: brew install python@3.13, or your package manager)."
    exit 1
  fi
  echo "Creating .venv with $(command -v "$PY") ..."
  "$PY" -m venv .venv
fi

echo "Installing the tested package versions (requirements-lock.txt) ..."
.venv/bin/python -m pip install --disable-pip-version-check --upgrade pip --quiet
.venv/bin/python -m pip install --disable-pip-version-check -r requirements-lock.txt --quiet

echo "Checking the install ..."
.venv/bin/python -c "import numpy, scipy, matplotlib, softrobot_sim; print('  SoftRobot Sim', softrobot_sim.__version__, '| numpy', numpy.__version__, '| scipy', scipy.__version__)"

echo
echo "Done. Start it with:  .venv/bin/python -m softrobot_sim     (python3 app.py also uses .venv automatically)"
