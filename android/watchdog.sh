#!/data/data/com.termux/files/usr/bin/bash
# lifecoach 看门狗 v2（2026-11-23）：每 60s 一轮。
#   录音进程不在了 → 拉起；心跳超过 STALE 秒没动（外调用挂死/系统冻结后残留）→ 杀掉重启。
#   顺带每轮续一次 wake-lock（MIUI 杀掉录音进程后锁不丢）。
set -u
ENV_FILE="${LIFECOACH_ENV_FILE:-$HOME/.lifecoach.env}"
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
LOG="$WORK/logs/recorder.log"
HB_FILE="$WORK/heartbeat"
PIDFILE="$WORK/recorder.pid"
STALE_SECONDS="${LIFECOACH_WATCHDOG_STALE:-180}"
umask 077
mkdir -p "$WORK/logs"

exec 8>>"$WORK/watchdog.lock"
flock -n 8 || exit 0
echo $$ > "$WORK/watchdog.pid"

log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; }
start_recorder() {
  nohup "$WORK/record_upload.sh" >> "$LOG" 2>&1 &
  echo $! > "$PIDFILE"
  log "recorder (re)started by watchdog pid=$!"
}

log "watchdog started (stale>${STALE_SECONDS}s)"
while :; do
  sleep 60
  termux-wake-lock >/dev/null 2>&1 || true
  PID="$(cat "$PIDFILE" 2>/dev/null || true)"
  if [ -z "$PID" ] || ! kill -0 "$PID" 2>/dev/null; then
    log "watchdog: recorder not running -> start"
    start_recorder
    continue
  fi
  HB="$(cat "$HB_FILE" 2>/dev/null || echo 0)"
  AGE=$(( $(date +%s) - ${HB:-0} ))
  if [ "$AGE" -gt "$STALE_SECONDS" ]; then
    log "watchdog: heartbeat stale ${AGE}s -> restart recorder"
    kill "$PID" 2>/dev/null
    sleep 3
    start_recorder
  fi
done
