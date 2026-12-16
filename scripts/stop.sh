#!/data/data/com.termux/files/usr/bin/bash
cd "$(dirname "$0")/.."
ROOT="$(pwd)"
pkill -f "scripts/start.sh"   # 재시작 루프 먼저
pkill -f "llama-server"
pkill -f "python bot.py"
rm -f logs/start.pid
termux-wake-unlock
echo "정지 완료"
