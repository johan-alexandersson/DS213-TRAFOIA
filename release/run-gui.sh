#!/usr/bin/env bash
# One-command launcher for the DS213 browser GUI. Finds the repo, starts gui.py,
# and (optionally) opens a browser. Pass extra flags through, e.g. --synthetic.
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GUI="$ROOT/DS213-TRAFOIA/host/gui.py"
PORT="${PORT:-8213}"
echo "DS213 GUI -> http://127.0.0.1:$PORT   (Ctrl-C to stop)"
( sleep 2; command -v xdg-open >/dev/null && xdg-open "http://127.0.0.1:$PORT" >/dev/null 2>&1 || true ) &
exec python3 "$GUI" --port "$PORT" "$@"
