#!/data/data/com.termux/files/usr/bin/bash
# 停录音守护：先杀录音循环，再杀看门狗，撤通知、放唤醒锁。不删任何文件。
set -u
ENV_FILE="${LIFECOACH_ENV_FILE:-$HOME/.lifecoach.env}"
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
for pidfile in recorder.pid watchdog.pid; do
  PID="$(cat "$WORK/$pidfile" 2>/dev/null || true)"
  [ -n "$PID" ] && kill "$PID" 2>/dev/null
done
sleep 1
termux-notification --remove lifecoach_rec >/dev/null 2>&1 || true
termux-wake-unlock >/dev/null 2>&1 || true
echo "stopped（开机自启动仍在，重启手机后会自动拉起）"
