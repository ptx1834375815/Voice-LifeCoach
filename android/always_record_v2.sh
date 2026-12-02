#!/data/data/com.termux/files/usr/bin/bash
# v2：修复录音只录几秒/反复弹窗。每段 300 s，用 -i 轮询确认真在录；失败写日志并重试。
. ~/.lifecoach.env
W=~/lifecoach; Q=$W/queue; mkdir -p $Q $W/sent $W/logs; L=$W/logs/always.log
exec 9>$W/always.lock; flock -n 9 || { echo 已在运行; exit 0; }
termux-wake-lock
termux-notification --ongoing --id rec --title 录音中 --content "连续录音v2" --priority low
up(){ for f in $Q/*.m4a; do [ -s "$f" ] || continue
  c=$(curl -s --noproxy '*' -m 120 -o /dev/null -w '%{http_code}' -X POST \
   -H "X-Lifecoach-Token: $LIFECOACH_TOKEN" -H "X-Filename: $(basename $f)" \
   -H 'Content-Type: audio/mp4' --data-binary @"$f" \
   http://$LIFECOACH_HOST:${LIFECOACH_PORT:-8787}/upload)
  [ "$c" = 200 ] && mv "$f" $W/sent/ || { echo "$(date +%T) 上传失败 $c" >>$L; break; }; done
  find $W/sent -mtime +2 -delete; }
while true; do
  f=$Q/xm_$(date +%Y%m%d_%H%M%S).m4a
  termux-microphone-record -q >/dev/null 2>&1; sleep 1
  termux-microphone-record -f "$f" -l 300 -e aac -b 64000 -r 16000 -c 1 >/dev/null 2>&1
  sleep 5
  termux-microphone-record -i 2>/dev/null | grep -q '"isRecording": true' || { echo "$(date +%T) 未在录音，10s 后重试" >>$L; sleep 10; continue; }
  while termux-microphone-record -i 2>/dev/null | grep -q '"isRecording": true'; do sleep 10; done
  s=$(stat -c %s "$f" 2>/dev/null || echo 0); [ "$s" -lt 500000 ] && echo "$(date +%T) 段过小 ${s}B（被系统打断?）" >>$L
  up &
done
