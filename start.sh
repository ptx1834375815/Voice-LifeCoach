#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"
PY="${LIFECOACH_PYTHON:-python3}"
SESSION="${LIFECOACH_SESSION:-lifecoach_run}"
if [[ ! -x "$PY" ]]; then
  echo "python not found: $PY (set LIFECOACH_PYTHON)" >&2
  exit 1
fi
if ! command -v tmux >/dev/null 2>&1; then
  echo "tmux not found. Run on host: cd $ROOT && $PY -m lifecoach.supervisor" >&2
  exit 1
fi
mkdir -p inbox_audio transcript state logs feishu_audio
"$PY" - <<'PYCODE'
from lifecoach.config import ensure_upload_token
ensure_upload_token()
PYCODE
if tmux has-session -t "$SESSION" 2>/dev/null; then
  echo "session $SESSION already running"
  "$PY" -m lifecoach.status
  exit 0
fi
if ! tmux new-session -d -s "$SESSION" -c "$ROOT" \
  "exec '$PY' -m lifecoach.supervisor >> '$ROOT/logs/supervisor.log' 2>&1"; then
  echo "tmux failed. Run directly: cd $ROOT && $PY -m lifecoach.supervisor" >&2
  exit 1
fi
sleep 2
"$PY" -m lifecoach.status
echo "started tmux session $SESSION; token stored in env file or state/ (not printed)"
