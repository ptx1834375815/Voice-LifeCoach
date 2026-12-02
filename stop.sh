#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PY="${LIFECOACH_PYTHON:-python3}"
SESSION="${LIFECOACH_SESSION:-lifecoach_run}"
PID=""
if [[ -f state/supervisor.pid ]]; then
  PID="$("$PY" - <<'PYCODE'
import json
try:
    print(json.load(open("state/supervisor.pid")).get("pid", ""))
except Exception:
    print("")
PYCODE
)"
fi
if [[ -n "$PID" ]] && kill -0 "$PID" 2>/dev/null; then
  kill -TERM "$PID"
  for _ in $(seq 1 30); do
    kill -0 "$PID" 2>/dev/null || break
    sleep 0.5
  done
  if kill -0 "$PID" 2>/dev/null; then
    kill -KILL "$PID"
  fi
  echo "stopped supervisor pid=$PID"
fi
if command -v tmux >/dev/null 2>&1 && tmux has-session -t "$SESSION" 2>/dev/null; then
  tmux kill-session -t "$SESSION"
  echo "closed tmux session $SESSION"
fi
"$PY" -m lifecoach.status || true
