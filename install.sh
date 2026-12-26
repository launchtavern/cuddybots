#!/usr/bin/env bash
# Local Bot Studio by Launch Tavern - installer for macOS (Apple Silicon & Intel) and Linux
set -e
cd "$(dirname "$0")"

echo
echo " Local Bot Studio by Launch Tavern - Install"
echo " ------------------------------------------"
echo

if ! command -v python3 >/dev/null 2>&1; then
  echo " Python 3 was not found."
  echo " Please install Python 3.10 or newer from https://www.python.org/downloads/"
  echo " (macOS: you can also run 'brew install python'), then run ./install.sh again."
  exit 1
fi

if ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)'; then
  echo " Your python3 is older than 3.10 ($(python3 -V 2>&1))."
  echo " Please install Python 3.10 or newer and run ./install.sh again."
  exit 1
fi

if [ ! -x ".venv/bin/python" ]; then
  echo " Creating the .venv folder..."
  if ! python3 -m venv .venv; then
    echo " Could not create .venv. On Debian/Ubuntu you may need: sudo apt install python3-venv"
    exit 1
  fi
fi

echo " Installing requirements..."
".venv/bin/python" -m pip install --upgrade pip >/dev/null 2>&1 || true
".venv/bin/python" -m pip install -r requirements.txt || true
if ! ".venv/bin/python" -c 'import pypdf' >/dev/null 2>&1; then
  echo " Retrying the PDF reader install..."
  ".venv/bin/python" -m pip install 'pypdf>=4.0.0' || true
fi
if ! ".venv/bin/python" -c 'import pypdf' >/dev/null 2>&1; then
  echo
  echo " The PDF reader pypdf could not be installed. Local Bot Studio still runs,"
  echo " but PDFs may not index until you run: .venv/bin/python -m pip install pypdf"
fi

chmod +x start.sh "Local-Bot-Studio.command" 2>/dev/null || true

echo
echo " Done! Start Local Bot Studio with ./start.sh (macOS: or double-click Local-Bot-Studio.command)."
echo
