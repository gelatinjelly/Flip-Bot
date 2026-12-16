#!/data/data/com.termux/files/usr/bin/bash
# 봇 + llama-server 를 백그라운드로 띄우고, 죽으면 10초 뒤 자동 재시작
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

PIDFILE=logs/start.pid
mkdir -p logs
if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  echo "이미 실행 중이에요. 다시 띄우려면 ./scripts/stop.sh 먼저."
  exit 1
fi

set -a; . ./.env; set +a
termux-wake-lock

run_forever() {
  local name=$1; shift
  while true; do
    echo "[$(date '+%F %T')] start $name" >> "logs/$name.log"
    "$@" >> "logs/$name.log" 2>&1
    echo "[$(date '+%F %T')] $name exited ($?) — 10초 뒤 재시작" >> "logs/$name.log"
    sleep 10
  done
}

if [ "${LLM_ENABLED:-1}" = "1" ]; then
  if [ -n "$LLM_MODEL" ]; then
    MODEL_ARGS=(-m "$LLM_MODEL")
  else
    MODEL_ARGS=(-hf "$LLM_HF")
  fi
  run_forever llama "${LLAMA_BIN:-llama-server}" "${MODEL_ARGS[@]}" \
    -t "${LLM_THREADS:-4}" -c "${LLM_CTX:-4096}" \
    --host 127.0.0.1 --port "${LLM_PORT:-8080}" &
  disown
fi

run_forever bot python bot.py &
echo $! > "$PIDFILE"
disown

echo "실행됨! Termux 창을 닫아도 계속 돌아가요."
echo "로그: tail -f $ROOT/logs/bot.log  /  tail -f $ROOT/logs/llama.log"
