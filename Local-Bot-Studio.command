#!/usr/bin/env bash
# Local Bot Studio by Launch Tavern - double-click launcher for macOS Finder
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  bash ./install.sh || exit 1
fi

bash ./start.sh
