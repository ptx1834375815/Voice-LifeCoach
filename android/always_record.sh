#!/data/data/com.termux/files/usr/bin/bash
# 连续录音（不做静音判断），每 5 分钟一段；能连上电脑就上传，连不上先存手机，恢复后补传。
. ~/.lifecoach.env
W=~/lifecoach; Q=$W/queue; mkdir -p $Q $W/sent $W/logs; L=$W/logs/always.log
exec 9>$W/always.lock; flock -n 9 || { echo 已在运行; exit 0; }
termux-wake-lock
termux-notification --ongoing --id rec --title 录音中 --content "连续录音+自动上传"
up(){ for f in $Q/*.m4a; do [ -s "$f" ] || continue
  c=$(curl -s --noproxy '*' -m 60 -o /dev/null -w '%{http_code}' -X POST \
   -H "X-Lifecoach-Token: $LIFECOACH_TOKEN" -H "X-Filename: $(basename $f)" \
   -H 'Content-Type: audio/mp4' --data-binary @"$f" \
   http://$LIFECOACH_HOST:${LIFECOACH_PORT:-8787}/upload)
  if [ "$c" = 200 ]; then mv "$f" $W/sent/; else echo "$(date +%T) 上传失败 $c" >>$L; break; fi; done
  find $W/sent -mtime +2 -delete; }
while true; do
  f=$Q/xm_$(date +%Y%m%d_%H%M%S).m4a
  termux-microphone-record -q >/dev/null 2>&1
  termux-microphone-record -f "$f" -l 300 -e aac -b 48000 -r 16000 -c 1 >/dev/null 2>&1
  sleep 302; termux-microphone-record -q >/dev/null 2>&1
  [ -s "$f" ] || echo "$(date +%T) 录音为空，检查麦克风权限" >>$L
  up &
done
