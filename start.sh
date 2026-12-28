#!/usr/bin/env bash
# Local Bot Studio by Launch Tavern - launcher for macOS (Apple Silicon & Intel) and Linux
cd "$(dirname "$0")"

if [ ! -x ".venv/bin/python" ]; then
  echo " First run: setting up Local Bot Studio..."
  bash ./install.sh || true
fi

# Make sure the PDF reader is present in an older .venv created before pypdf was included (short timeout for offline PCs).
if [ -x ".venv/bin/python" ] && ! ".venv/bin/python" -c 'import pypdf' >/dev/null 2>&1; then
  ".venv/bin/python" -m pip install --retries 1 --timeout 3 -r requirements.txt >/dev/null 2>&1 || true
fi

if [ -x ".venv/bin/python" ]; then
  PY=".venv/bin/python"
else
  echo " Setup did not finish. Trying the system python3 instead."
  PY="python3"
fi

export BOT_STUDIO_PORT="${BOT_STUDIO_PORT:-8765}"
URL="http://127.0.0.1:${BOT_STUDIO_PORT}"

echo " Starting Local Bot Studio on ${URL}"
"$PY" server.py &
SERVER_PID=$!

(
  READY=0
  for _ in $(seq 1 40); do
    if ! kill -0 "$SERVER_PID" 2>/dev/null; then
      exit 0
    fi
    if curl -sf "${URL}/api/health" 2>/dev/null | grep -q '"version"'; then
      READY=1
      break
    fi
    sleep 0.25
  done
  if [ "$READY" = "1" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
    case "$(uname -s)" in
      Darwin) open "${URL}" >/dev/null 2>&1 || true ;;
      *) if command -v xdg-open >/dev/null 2>&1; then xdg-open "${URL}" >/dev/null 2>&1 || true; fi ;;
    esac
  fi
) &

trap 'kill "$SERVER_PID" 2>/dev/null || true' INT TERM
wait "$SERVER_PID"
