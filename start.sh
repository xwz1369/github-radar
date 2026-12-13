#!/bin/sh
# 一键把站点拉起来（手机重连 Wi-Fi、系统清后台之后跑这一句就行）
#   局域网内别人也能看：./start.sh
#   只给自己看（更安全）：RADAR_HOST=127.0.0.1 ./start.sh
set -e
cd "$(dirname "$0")"
HOST="${RADAR_HOST:-0.0.0.0}"
PORT="${RADAR_PORT:-8848}"

if curl -s -o /dev/null -m 2 "http://127.0.0.1:$PORT/"; then
  echo "已经在跑了：http://127.0.0.1:$PORT/"
else
  RADAR_HOST="$HOST" RADAR_PORT="$PORT" setsid nohup python3 -u server.py > data/server.log 2>&1 < /dev/null &
  sleep 2
  if curl -s -o /dev/null -m 3 "http://127.0.0.1:$PORT/"; then
    echo "已启动"
  else
    echo "没起来，看日志：data/server.log"
    tail -5 data/server.log
    exit 1
  fi
fi

IP=$(hostname -I 2>/dev/null | awk '{print $1}')
echo "本机：   http://127.0.0.1:$PORT/"
[ -n "$IP" ] && echo "局域网： http://$IP:$PORT/"
echo "离线包： /sdcard/Download/DSH-Go/github-radar.html （不需要服务，双击就开）"
echo "重建离线包：python3 build_offline.py"
