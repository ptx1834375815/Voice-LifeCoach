#!/data/data/com.termux/files/usr/bin/bash
# 停止当前 Termux API 录音，重新录一段 5 分钟音频；只保存到手机，不上传。
set -u

if ! command -v termux-microphone-record >/dev/null 2>&1; then
  echo "未找到 Termux API：请安装 Termux:API App，并执行 pkg install termux-api"
  exit 1
fi

termux-microphone-record -q >/dev/null 2>&1 || true
DIR="$HOME/lifecoach/queue"
mkdir -p "$DIR"
FILE="$DIR/rerecord_$(date +%Y%m%d_%H%M%S).m4a"

echo "开始重新录音，时长 5 分钟：$FILE"
if ! termux-microphone-record -f "$FILE" -l 300 -e aac -b 48000 -r 16000 -c 1 >/dev/null 2>&1; then
  echo "录音启动失败，请检查 Termux:API 和麦克风权限"
  exit 1
fi

sleep 302
termux-microphone-record -q >/dev/null 2>&1 || true

if [ -s "$FILE" ]; then
  echo "录音完成：$FILE"
else
  echo "录音为空，请检查麦克风权限后重试"
  exit 1
fi
