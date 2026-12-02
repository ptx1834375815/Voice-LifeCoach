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
