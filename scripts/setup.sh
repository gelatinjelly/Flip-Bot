#!/data/data/com.termux/files/usr/bin/bash
# Termux 초기 설정 (처음 한 번만)
set -e
cd "$(dirname "$0")/.."
ROOT="$(pwd)"

echo "== 패키지 설치 =="
pkg update -y && pkg upgrade -y
pkg install -y python git termux-api llama-cpp

echo "== 파이썬 패키지 설치 =="
# aiohttp 계열 C 확장 빌드를 건너뛰고 순수 파이썬으로 설치 (Termux에서 빌드 실패 방지)
export AIOHTTP_NO_EXTENSIONS=1 YARL_NO_EXTENSIONS=1 MULTIDICT_NO_EXTENSIONS=1 \
       FROZENLIST_NO_EXTENSIONS=1 PROPCACHE_NO_EXTENSIONS=1
pip install -r requirements.txt

mkdir -p logs
[ -f .env ] || { cp .env.example .env; echo ">> .env 를 만들었어요. 토큰을 채워 넣으세요: nano $ROOT/.env"; }
chmod +x scripts/*.sh

echo "== 재부팅 시 자동 실행 (Termux:Boot) =="
mkdir -p ~/.termux/boot
cat > ~/.termux/boot/flipbot.sh <<EOF
#!/data/data/com.termux/files/usr/bin/sh
termux-wake-lock
sleep 20
$ROOT/scripts/start.sh
EOF
chmod +x ~/.termux/boot/flipbot.sh

echo "== 확인 =="
if termux-battery-status >/dev/null 2>&1; then
  echo "배터리 읽기 OK: $(termux-battery-status | tr -d '\n ')"
else
  echo "!! termux-battery-status 실패 — F-Droid에서 Termux:API 앱을 설치했는지 확인하세요"
fi
command -v llama-server >/dev/null && echo "llama-server OK" || echo "!! llama-server 없음 (README의 직접 빌드 참고)"
echo "완료! 이제 nano .env 로 설정하고 ./scripts/start.sh"
