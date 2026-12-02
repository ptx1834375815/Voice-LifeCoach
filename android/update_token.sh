#!/data/data/com.termux/files/usr/bin/bash
# Update the phone-side upload token without echoing it, then restart recorder+watchdog (v2).
set -euo pipefail
ENV_FILE="${LIFECOACH_ENV_FILE:-$HOME/.lifecoach.env}"
WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
TOKEN="${LIFECOACH_TOKEN:-}"

if [ -z "$TOKEN" ]; then
  read -rsp "Paste new LIFECOACH_TOKEN (hidden): " TOKEN
  echo
fi
[ -n "$TOKEN" ] || { echo "empty token" >&2; exit 1; }
[ -f "$ENV_FILE" ] || { echo "missing $ENV_FILE; run setup_xiaomi.sh first" >&2; exit 1; }
case "$TOKEN" in
  *[!A-Za-z0-9_-]*)
    echo "token contains unexpected characters; expected URL-safe token" >&2
    exit 1
    ;;
esac

TMP="$ENV_FILE.new.$$"
awk -v tok="$TOKEN" '
  BEGIN { done = 0 }
  /^LIFECOACH_TOKEN=/ {
    if (!done) { print "LIFECOACH_TOKEN=\047" tok "\047"; done = 1 }
    next
  }
  { print }
  END { if (!done) print "LIFECOACH_TOKEN=\047" tok "\047" }
' "$ENV_FILE" > "$TMP"
chmod 600 "$TMP"
mv "$TMP" "$ENV_FILE"

# 重启双进程（v1 只重启录音进程，看门狗会把它拉回来导致口令半更新，这里先停干净再拉起）
if [ -x "$WORK/stop_all.sh" ]; then
  bash "$WORK/stop_all.sh" >/dev/null 2>&1 || true
  sleep 1
  bash "$WORK/start_all.sh"
else
  # 兼容尚未装 v2 的手机：退回只重启录音脚本
  PIDFILE="$WORK/recorder.pid"
  if [ -f "$PIDFILE" ]; then
    OLD_PID="$(cat "$PIDFILE" 2>/dev/null || true)"
    if [ -n "$OLD_PID" ] && kill -0 "$OLD_PID" 2>/dev/null; then
      kill "$OLD_PID" 2>/dev/null || true
      sleep 1
    fi
  fi
  mkdir -p "$WORK/logs"
  nohup "$WORK/record_upload.sh" >> "$WORK/logs/recorder.log" 2>&1 &
  echo $! > "$PIDFILE"
fi
echo "phone token updated; recorder restarted pid=$(cat "$WORK/recorder.pid" 2>/dev/null)"
