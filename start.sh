#!/usr/bin/env bash
# Local Bot Studio by Launch Tavern - launcher for macOS (Apple Silicon & Intel) and Linux
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo " First run: setting up Local Bot Studio..."
  bash ./install.sh || true
fi

# Make sure the PDF reader is present in an older .venv created before pypdf was included.
if [ -x ".venv/bin/python" ] && ! ".venv/bin/python" -c 'import pypdf' >/dev/null 2>&1; then
  ".venv/bin/python" -m pip install -r requirements.txt >/dev/null 2>&1 || true
fi

if [ -x ".venv/bin/python" ]; then
  # shellcheck disable=SC1091
  source ".venv/bin/activate"
  PY="python"
else
  echo " Setup did not finish. Trying the system python3 instead."
  PY="python3"
fi

export BOT_STUDIO_PORT="${BOT_STUDIO_PORT:-8765}"
URL="http://127.0.0.1:${BOT_STUDIO_PORT}"

echo " Starting Local Bot Studio on ${URL}"
(
  for _ in $(seq 1 40); do
    if curl -s -o /dev/null "${URL}/api/health" 2>/dev/null; then break; fi
    sleep 0.25
  done
  case "$(uname -s)" in
    Darwin) open "${URL}" >/dev/null 2>&1 || true ;;
    *) if command -v xdg-open >/dev/null 2>&1; then xdg-open "${URL}" >/dev/null 2>&1 || true; fi ;;
  esac
) &

"$PY" server.py
