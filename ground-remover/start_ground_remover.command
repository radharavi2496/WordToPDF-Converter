#!/usr/bin/env bash
# Double-click to start Ground Remover (macOS), or run:  bash start_ground_remover.command  (Linux)
# Installs the needed Python packages the first time, then opens the window.
cd "$(dirname "$0")" || exit 1

PY=""
for c in python3 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c "import sys; sys.exit(sys.version_info < (3, 8))" 2>/dev/null; then
        PY="$c"; break
    fi
done
if [ -z "$PY" ]; then
    echo "Python 3.8 or newer was not found. Install it from https://www.python.org/downloads/"
    read -r -p "Press Enter to close..."; exit 1
fi

if ! "$PY" -c "import numpy, scipy, laspy, lazrs, plyfile" 2>/dev/null; then
    echo "Installing required packages - first start only..."
    "$PY" -m pip install --user --disable-pip-version-check -r requirements.txt \
      || "$PY" -m pip install --user --break-system-packages --disable-pip-version-check -r requirements.txt \
      || { echo "Could not install the packages."; read -r -p "Press Enter to close..."; exit 1; }
fi

if ! "$PY" -c "import tkinter" 2>/dev/null; then
    echo "Your Python has no tkinter."
    echo "  macOS (Homebrew):  brew install python-tk"
    echo "  Ubuntu/Debian:     sudo apt install python3-tk"
    read -r -p "Press Enter to close..."; exit 1
fi

"$PY" ground_remover_gui.py || read -r -p "Ground Remover stopped with an error. Press Enter to close..."
