#!/data/data/com.termux/files/usr/bin/bash
# One-shot installer v2 for Xiaomi/HyperOS + Termux + Tailscale（2026-11-23 加固版）。
# 相比 v1（11-12 初版）：新增看门狗、常驻前台通知、心跳、损坏段隔离 bad/、
# 上传退避与队列停手、互助拉起；开机脚本改为一键拉起双进程。
# 在 Termux 里运行：bash setup_xiaomi.sh
set -euo pipefail
TEST="${LIFECOACH_TERMUX_TEST:-0}"
if [ "$TEST" != "1" ] && [ -z "${PREFIX:-}" ]; then
  echo "请先安装 Termux，并在 Termux 里运行本脚本。" >&2
  exit 1
fi
WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
ENV_FILE="$HOME/.lifecoach.env"
BOOT="$HOME/.termux/boot/start-lifecoach.sh"
LOG="$WORK/logs/recorder.log"
HOST="${LIFECOACH_HOST:-}"
PORT="${LIFECOACH_PORT:-8787}"
TOKEN="${LIFECOACH_TOKEN:-}"
SILENCE="${LIFECOACH_SILENCE_DB:--42}"

if [ -z "$HOST" ]; then
  read -rp "电脑 Tailscale IP [100.76.244.65]: " HOST
  HOST="${HOST:-100.76.244.65}"
fi
if [ -z "$TOKEN" ]; then
  read -rsp "粘贴服务端 env 文件里的 LIFECOACH_TOKEN（输入不显示）: " TOKEN
  echo
fi
if [ -z "$HOST" ] || [ -z "$TOKEN" ]; then
  echo "host/token 不能为空" >&2
  exit 1
fi

if [ "$TEST" != "1" ]; then
  echo "安装 Termux 依赖（只需一次）..."
  pkg install -y termux-api ffmpeg curl coreutils
  command -v termux-microphone-record >/dev/null || { echo "缺少 termux-api" >&2; exit 1; }
  command -v ffmpeg >/dev/null || { echo "缺少 ffmpeg" >&2; exit 1; }
  command -v ffprobe >/dev/null || { echo "缺少 ffprobe" >&2; exit 1; }
  command -v curl >/dev/null || { echo "缺少 curl" >&2; exit 1; }
  command -v flock >/dev/null || { echo "缺少 coreutils(flock)" >&2; exit 1; }
  if command -v pm >/dev/null 2>&1; then
    for pkg in com.termux.api com.termux.boot; do
      if ! pm list packages 2>/dev/null | grep -q "$pkg"; then
        echo "缺少 Android 插件 $pkg：请从 F-Droid 安装 Termux:API 和 Termux:Boot 后重跑。" >&2
        exit 1
      fi
    done
  else
    echo "警告：找不到 pm，无法自动核对 Termux:API/Termux:Boot，请确认两者已安装。" >&2
  fi
fi

umask 077
mkdir -p "$WORK/queue" "$WORK/sent" "$WORK/tmp" "$WORK/bad" "$WORK/logs" "$(dirname "$BOOT")"
# 保留手机上旧版录音脚本做现场对照（不删除任何文件）
if [ -f "$WORK/record_upload.sh" ] && [ ! -f "$WORK/record_upload.sh.v1_backup" ]; then
  cp "$WORK/record_upload.sh" "$WORK/record_upload.sh.v1_backup" 2>/dev/null || true
fi

cat > "$ENV_FILE" <<ENVFILE
LIFECOACH_HOST='$HOST'
LIFECOACH_PORT='$PORT'
LIFECOACH_TOKEN='$TOKEN'
LIFECOACH_SILENCE_DB='$SILENCE'
LIFECOACH_WORK='$WORK'
ENVFILE
chmod 600 "$ENV_FILE"

cat > "$WORK/record_upload.sh" <<'RECORDER_SCRIPT'
#!/data/data/com.termux/files/usr/bin/bash
# lifecoach 手机录音守护 v2（2026-11-23）
# 针对 MIUI/HyperOS 冻结中断的加固版。变更：
#   1) 常驻前台通知（termux-notification --ongoing，每轮状态更新，锁屏可见进程活着）
#   2) 心跳文件 heartbeat，供 watchdog.sh 判死循环
#   3) 单实例 flock 锁，开机/看门狗/手动重复启动都安全
#   4) 损坏段隔离：moov 缺失的半截 m4a 移入 bad/，绝不传服务端
#   5) 上传失败退避 3/8/20s，队列重试遇服务器不通即停手，下轮再来
#   6) 所有外部调用 timeout 限界，杜绝 ffmpeg/curl 挂死
#   7) 每 5 轮续锁 wake-lock；每 50 轮互助拉起被杀的 watchdog
# 音量门槛保持 -42dB 不加严：实测最轻可转写语音 mean -42.4/max -25.7，
# 与背景噪声同分布，加严会误杀真实轻声；空段由服务端 VAD 秒级滤掉，成本极低。
set -u

ENV_FILE="${LIFECOACH_ENV_FILE:-$HOME/.lifecoach.env}"
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
: "${LIFECOACH_HOST:?LIFECOACH_HOST missing}"
: "${LIFECOACH_TOKEN:?LIFECOACH_TOKEN missing}"
PORT="${LIFECOACH_PORT:-8787}"
SILENCE_DB="${LIFECOACH_SILENCE_DB:--42}"
PROBE_SECONDS="${LIFECOACH_PROBE_SECONDS:-2}"
PROBE_GAP="${LIFECOACH_PROBE_GAP:-5}"
SEGMENT_SECONDS="${LIFECOACH_SEGMENT_SECONDS:-20}"
WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
QUEUE="$WORK/queue"
SENT="$WORK/sent"
TMP="$WORK/tmp"
BAD="$WORK/bad"
LOG="$WORK/logs/recorder.log"
HB_FILE="$WORK/heartbeat"
umask 077
mkdir -p "$QUEUE" "$SENT" "$TMP" "$BAD" "$WORK/logs"

# 单实例锁：拿不到锁说明已在运行，立即退出（谁后启动谁退出）
exec 9>>"$WORK/recorder.lock"
flock -n 9 || exit 0
echo $$ > "$WORK/recorder.pid"

log() { printf '%s %s\n' "$(date '+%F %T')" "$*" >> "$LOG"; }
heartbeat() { date +%s > "$HB_FILE"; }
notify() {
  termux-notification --ongoing --id lifecoach_rec \
    --title "LifeCoach 录音守护" --content "$1" >/dev/null 2>&1 || true
}
wakelock() { termux-wake-lock >/dev/null 2>&1 || true; }
stop_notify() {
  termux-notification --remove lifecoach_rec >/dev/null 2>&1 \
    || termux-notification --id lifecoach_rec --content "录音守护已停止" >/dev/null 2>&1 \
    || true
}
trap 'stop_notify; termux-wake-unlock >/dev/null 2>&1 || true' EXIT INT TERM

record() {
  local out="$1" seconds="$2"
  [ -f "$out" ] && mv "$out" "$TMP/prev_$(basename "$out")" 2>/dev/null
  termux-microphone-record -f "$out" -l "$seconds" -e aac -b 64000 -r 16000 -c 1 >/dev/null 2>&1
  sleep "$((seconds + 1))"
  timeout 5 termux-microphone-record -q >/dev/null 2>&1
  sleep 0.5
  [ -s "$out" ]
}

# 一次解码同取 mean/max 两个响度，供日志诊断（判声仍只用 mean）
levels() {
  timeout 20 ffmpeg -nostdin -hide_banner -i "$1" -af volumedetect -f null - 2>&1 \
    | awk '/mean_volume:/{m=$5} /max_volume:/{x=$5} END{printf "%s %s\n", m, x}'
}

valid_audio() {
  # 冻结/被杀的典型产物是缺 moov 的空壳文件（ffprobe 读不出时长）
  [ -s "$1" ] || return 1
  timeout 10 ffprobe -v error -show_entries format=duration -of csv=p=0 "$1" 2>/dev/null \
    | awk -F. '$1+0>=1{ok=1} END{exit ok?0:1}'
}

queue_count() { ls -1 "$QUEUE" 2>/dev/null | wc -l; }

upload_file() {
  local file="$1" delay name
  name="$(basename "$file")"
  for delay in 3 8 20; do
    heartbeat
    if timeout 45 curl -fsS --connect-timeout 5 --max-time 40 \
      -H "X-Lifecoach-Token: $LIFECOACH_TOKEN" \
      -H "X-Filename: $name" \
      -H "Content-Type: audio/mp4" \
      --data-binary "@$file" \
      "http://${LIFECOACH_HOST}:${PORT}/upload" >/dev/null 2>&1; then
      mv "$file" "$SENT/$name" 2>/dev/null
      log "uploaded $name"
      return 0
    fi
    sleep "$delay"
  done
  log "upload failed $name"
  return 1
}

retry_queue() {
  local f
  for f in "$QUEUE"/*; do
    [ -f "$f" ] || continue
    if ! upload_file "$f"; then
      log "queue retry aborted (server unreachable?), pending=$(queue_count)"
      break
    fi
  done
}

wakelock
log "recorder v2 started host=${LIFECOACH_HOST}:${PORT} silence_db=${SILENCE_DB} probe=${PROBE_SECONDS}s gap=${PROBE_GAP}s"
notify "守护启动 ${LIFECOACH_HOST}:${PORT} 阈值${SILENCE_DB}dB"
heartbeat

LOOP=0
while :; do
  LOOP=$((LOOP + 1))
  heartbeat
  [ $((LOOP % 5)) -eq 0 ] && wakelock
  if [ $((LOOP % 50)) -eq 0 ]; then
    WPID="$(cat "$WORK/watchdog.pid" 2>/dev/null || true)"
    if [ -z "$WPID" ] || ! kill -0 "$WPID" 2>/dev/null; then
      nohup "$WORK/watchdog.sh" >> "$LOG" 2>&1 &
      log "watchdog restarted by recorder"
    fi
  fi

  retry_queue

  if ! record "$WORK/probe.m4a" "$PROBE_SECONDS"; then
    log "probe recording failed (loop $LOOP)"
    notify "探测录音失败（第${LOOP}轮）10s后重试"
    sleep 10
    continue
  fi

  read -r MEAN MAXV <<<"$(levels "$WORK/probe.m4a")"
  VOICED="$(awk -v m="${MEAN:-}" -v t="$SILENCE_DB" 'BEGIN{if(m!="" && m+0>=t+0) print 1; else print 0}')"

  if [ "$VOICED" != "1" ]; then
    if [ $((LOOP % 10)) -eq 0 ]; then
      notify "待机中 队列$(queue_count)个待传 · $(date '+%H:%M')"
    fi
    sleep "$PROBE_GAP"
    continue
  fi

  log "voice detected mean=${MEAN:-?}dB max=${MAXV:-?}dB; recording ${SEGMENT_SECONDS}s"

  if record "$WORK/tail.m4a" "$SEGMENT_SECONDS"; then
    printf "file '%s'\nfile '%s'\n" "$WORK/probe.m4a" "$WORK/tail.m4a" > "$WORK/concat.txt"
    STAMP="$(date +%Y%m%d_%H%M%S)"
    OUT="$WORK/xiaomi_${STAMP}.m4a"
    if ! timeout 30 ffmpeg -nostdin -hide_banner -v error -y -f concat -safe 0 \
      -i "$WORK/concat.txt" -c:a aac -b:a 64000 "$OUT" 2>/dev/null; then
      cp "$WORK/probe.m4a" "$OUT" 2>/dev/null
    fi
  else
    STAMP="$(date +%Y%m%d_%H%M%S)"
    OUT="$WORK/xiaomi_${STAMP}.m4a"
    cp "$WORK/probe.m4a" "$OUT" 2>/dev/null
  fi

  if [ -e "$OUT" ] && ! valid_audio "$OUT"; then
    mv "$OUT" "$BAD/$(basename "$OUT")" 2>/dev/null
    log "segment invalid (frozen mid-write?) -> bad/ $((queue_count)) queued"
    notify "检出损坏段（进程疑被冻结）已隔离到bad/"
    sleep 2
    continue
  fi

  if [ -s "$OUT" ]; then
    notify "检测到人声 mean=${MEAN:-?}dB → 录制上传中"
    if ! upload_file "$OUT"; then
      mv "$OUT" "$QUEUE/$(basename "$OUT")" 2>/dev/null
      notify "上传失败→本地缓存 队列$(queue_count)个待传"
    fi
  fi
  sleep 1
done
RECORDER_SCRIPT

cat > "$WORK/watchdog.sh" <<'WATCHDOG_SCRIPT'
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
WATCHDOG_SCRIPT

cat > "$WORK/start_all.sh" <<'START_SCRIPT'
#!/data/data/com.termux/files/usr/bin/bash
# 一键拉起录音守护 + 看门狗（重复执行安全：两脚本各自 flock 去重，后启动者自退）。
set -u
ENV_FILE="${LIFECOACH_ENV_FILE:-$HOME/.lifecoach.env}"
[ -f "$ENV_FILE" ] && . "$ENV_FILE"
WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
mkdir -p "$WORK/logs"
nohup "$WORK/record_upload.sh" >> "$WORK/logs/recorder.log" 2>&1 &
nohup "$WORK/watchdog.sh" >> "$WORK/logs/recorder.log" 2>&1 &
sleep 1
echo "recorder pid=$(cat "$WORK/recorder.pid" 2>/dev/null) watchdog pid=$(cat "$WORK/watchdog.pid" 2>/dev/null)"
echo "日志: tail -f $WORK/logs/recorder.log"
START_SCRIPT

cat > "$WORK/stop_all.sh" <<'STOP_SCRIPT'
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
STOP_SCRIPT

cat > "$BOOT" <<'BOOT_SCRIPT'
#!/data/data/com.termux/files/usr/bin/bash
export PATH="$PREFIX/bin:$PATH"
[ -f "$HOME/.lifecoach.env" ] && . "$HOME/.lifecoach.env"
export LIFECOACH_WORK="${LIFECOACH_WORK:-$HOME/lifecoach}"
mkdir -p "$LIFECOACH_WORK/logs"
termux-wake-lock >/dev/null 2>&1 || true
nohup "$LIFECOACH_WORK/start_all.sh" >> "$LIFECOACH_WORK/logs/recorder.log" 2>&1 &
BOOT_SCRIPT

chmod 700 "$WORK/record_upload.sh" "$WORK/watchdog.sh" "$WORK/start_all.sh" "$WORK/stop_all.sh" "$BOOT"
termux-wake-lock >/dev/null 2>&1 || true

if curl -fsS --connect-timeout 5 --max-time 10 "http://${HOST}:${PORT}/health" >/dev/null; then
  echo "上传口连通：http://${HOST}:${PORT}"
else
  echo "警告：健康检查未通。录音仍会启动，片段先排队，网络恢复后自动补传。"
fi

# 顺手把 MIUI 设置清单拉到手机（需 v2 服务端；拉不到不影响安装）
if curl -fsS --connect-timeout 5 --max-time 10 -H "X-Lifecoach-Token: $TOKEN" \
  "http://${HOST}:${PORT}/android/MIUI%E8%AE%BE%E7%BD%AE%E6%B8%85%E5%8D%95.md" \
  -o "$WORK/MIUI设置清单.md" 2>/dev/null; then
  echo "MIUI 设置清单已存到 \$WORK/MIUI设置清单.md"
fi

bash "$WORK/start_all.sh"

cat <<MSG
完成（v2 加固版）。当前配置：
  PC:       http://${HOST}:${PORT}/upload
  工作目录: $WORK
  日志:     $LOG（tail -f 看它走不走）
  开机启动: $BOOT（拉起 record_upload.sh + watchdog.sh 双进程）
  前台通知: 通知栏常驻"LifeCoach 录音守护"——它消失=进程被杀，按清单查 MIUI 设置

小米/HyperOS 必做（否则照样会被冻结，详见 MIUI设置清单.md）：
  0. 首次安装后分别打开一次 Termux:API、Termux:Boot
  1. 设置→应用设置→应用管理→Termux→自启动：开；省电策略→无限制
  2. Termux:Boot→自启动：开；省电策略→无限制
  3. Termux→权限→麦克风：允许
  4. 最近任务里下拉锁定 Termux（加清理白名单）
  5. Tailscale→省电策略→无限制
  6. 重启手机后手动打开一次 Termux（Android 14+ 后台麦克风限制），打开即生效

口令轮换：
  电脑端 ./rotate_token.sh 后，把 android/update_token.sh 送到手机执行
  （它会顺带 stop_all + start_all，看门狗一并重启）

停止/自检：bash $WORK/stop_all.sh    重启：bash $WORK/start_all.sh
MSG
