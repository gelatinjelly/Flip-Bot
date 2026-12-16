# FlipBot — 갤럭시 Z 플립3로 돌리는 24시간 디스코드 봇

- **폰 상태 감시**: `/status`, 배터리 온도·충전 끊김·배터리 부족 자동 경고
- **온디바이스 LLM**: `/ask` → 폰 안의 llama.cpp + Qwen3.5-2B가 답변
  매 요청마다 속도(tok/s)와 배터리 온도 변화를 `logs/llm_bench.csv`에 기록

```
디스코드 ──(웹소켓, 아웃바운드만)── bot.py ──localhost:8080── llama-server(Qwen GGUF)
                                       └─ termux-battery-status (Termux:API)
```
디스코드 봇은 폰이 디스코드로 먼저 접속하는 구조라서 **포트포워딩이나 고정 IP는 필요 없어요.**

---

## 1. 앱 설치 (전부 F-Droid에서)

| 앱 | 용도 |
|---|---|
| **Termux** | 리눅스 환경 |
| **Termux:API** | 배터리 온도 읽기 |
| **Termux:Boot** | 폰 재부팅 시 봇 자동 실행 (설치 후 앱을 **한 번 열어줘야** 활성화됨) |

> ⚠️ 플레이스토어 Termux와 F-Droid 애드온을 섞으면 서명이 달라서 서로 연동되지 않아요. 셋 다 F-Droid 버전으로 설치하세요.

## 2. 폰 설정 (24시간 운영에 꼭 필요)

1. **배터리 보호**: 설정 → 배터리 → 추가 배터리 설정 → 배터리 보호 **켜기** (최대 85%까지만 충전)
   24시간 충전할 때 배터리가 부푸는 걸 막는 가장 중요한 설정이에요. 이 상태에서는 `/status`가 "충전 멈춤"으로 표시되는데 정상이에요.
2. **절전 예외**: 설정 → 배터리 → 백그라운드 사용 제한 → Termux, Termux:API, Termux:Boot를 **"절전 예외 앱"**에 추가하고, 각 앱의 배터리 설정을 **"제한 없음"**으로 바꾸기
3. **하위 프로세스 제한 해제** (Android 12 이상): 개발자 옵션 → *"하위 프로세스 제한 사용 중지 / Disable child process restrictions"* 켜기
   이걸 안 켜면 안드로이드가 llama-server를 몰래 죽일 수 있어요. 메뉴 이름은 One UI 버전에 따라 조금 다를 수 있어요.
4. 와이파이 → 고급 설정에서 절전 관련 옵션 끄기, 폰 자동 업데이트 끄기 (밤에 재부팅되는 것 방지)
5. 폰은 **펼친 상태**로 통풍 잘 되는 곳에 세워두기 (케이스 빼는 것 추천)

## 3. 디스코드 봇 만들기

1. https://discord.com/developers/applications → New Application → **Bot** 탭 → Reset Token → 토큰 복사
2. **OAuth2 → URL Generator**: scopes에서 `bot`, `applications.commands` 체크 → Bot Permissions에서 `Send Messages`, `Embed Links` 체크 → 생성된 URL로 내 서버에 초대
3. 디스코드 설정 → 고급 → **개발자 모드 켜기** → 서버, 채널, 내 프로필을 우클릭(길게 누르기)해서 ID 복사 (`.env`의 `GUILD_ID`, `ALERT_CHANNEL_ID`, `OWNER_ID`에 사용)

## 4. 설치

Termux에서:

```bash
pkg install -y unzip
termux-setup-storage                     # 저장소 권한 허용
cp ~/storage/downloads/flipbot.zip ~ && cd ~ && unzip flipbot.zip
cd ~/flipbot
bash scripts/setup.sh                    # 패키지 설치 + Termux:Boot 등록
nano .env                                # 토큰과 ID 입력 (Ctrl+O 저장, Ctrl+X 나가기)
```

> GitHub에 올려서 `git clone`해도 돼요. `.gitignore`에 `.env`가 들어 있어서 토큰은 올라가지 않아요.

## 5. 실행, 정지, 로그

```bash
./scripts/start.sh        # 실행 (Termux 창을 닫아도 계속 돌아감)
./scripts/stop.sh         # 정지
tail -f logs/bot.log      # 봇 로그
tail -f logs/llama.log    # LLM 서버 로그 (첫 실행 때 모델 다운로드 진행 상황도 여기에 나옴)
```

**추천 순서**: 처음에는 `.env`에 `LLM_ENABLED=0`으로 두고 `/status`가 잘 되는지 확인 → 그다음 `LLM_ENABLED=1`로 바꾸고 다시 시작하기.

## 6. 명령어

| 명령어 | 설명 |
|---|---|
| `/status` | 배터리, 온도, 충전 상태, 메모리, 저장공간, LLM 서버 상태, 가동 시간 |
| `/ask 질문` | 폰 안의 Qwen에게 질문하기. 답변 아래에 모델명, 생성 속도, 걸린 시간, 온도 변화가 표시돼요 |
| `/llm` | LLM 서버 상태와 마지막 요청의 측정값 |

**자동 경고** (`ALERT_CHANNEL_ID` 채널로 보내고, 비어 있으면 DM으로):
- 온도 42°C 이상이면 주의, 45°C 이상이면 위험 경고 → 위험 단계에서는 `/ask`를 자동으로 거부해요. 기준보다 2°C 내려가야 경고가 풀려요.
- 충전이 끊기면 경고 (정전이나 케이블 빠짐 확인용)
- 충전이 안 되는 상태에서 배터리가 20% 이하로 떨어지면 경고

## 7. 모델 고르기 (= 경량화 실험)

`.env`의 `LLM_HF`만 바꾸면 돼요.

| 설정값 | 크기 | 비고 |
|---|---|---|
| `unsloth/Qwen3.5-0.8B-GGUF:Q4_0` | 약 0.5GB | 제일 빠름, 대신 답변 품질이 아쉬움 |
| `unsloth/Qwen3.5-2B-GGUF:Q4_0` | 약 1.2GB | **기본값**, 속도와 품질의 균형 |
| `unsloth/Qwen3.5-2B-GGUF:Q4_K_M` | 약 1.3GB | Q4_0과 비교해볼 대상 |
| `unsloth/Qwen3.5-4B-GGUF:Q4_0` | 약 2.5GB | 느리지만 똑똑함, 발열 주의 |

- **기본값이 Q4_0인 이유**: ARM CPU에서는 llama.cpp가 Q4_0을 더 빠른 형태로 바꿔서 돌리는 경우가 많아서, 보통 Q4_K_M보다 빨라요. 실제로 얼마나 차이 나는지가 바로 실험 포인트예요.
- **`LLM_THREADS=4`인 이유**: 스냅드래곤 888의 큰 코어는 4개(X1 1개 + A78 3개)예요. 8로 올리면 작은 코어까지 섞여서 오히려 느려질 수 있으니 직접 비교해 보세요.
- **기록**: `logs/llm_bench.csv`에 모델, 생성 tok/s, 프롬프트 tok/s, 시간, 온도 변화, 충전 상태가 쌓여요. 같은 질문으로 모델·양자화·스레드 수를 바꿔가며 측정하면 그대로 실험 표가 돼요.

## 8. 문제 해결

- **`/status`에서 배터리 읽기 실패**: Termux:API 앱이 설치됐는지, F-Droid 버전인지 확인하고 `termux-battery-status`를 직접 실행해 보기
- **슬래시 명령어가 안 보임**: `.env`에 `GUILD_ID`를 넣었는지, 초대할 때 `applications.commands`를 체크했는지 확인
- **llama.log에 `unknown model architecture`**: Termux에 설치된 llama.cpp 버전이 Qwen3.5보다 오래된 거예요. 최신 소스로 직접 빌드하세요:
  ```bash
  pkg install -y git cmake clang libandroid-spawn
  git clone --depth 1 https://github.com/ggml-org/llama.cpp ~/llama.cpp
  cd ~/llama.cpp && cmake -B build && cmake --build build --config Release -j4 --target llama-server
  # 그다음 .env 에 추가: LLAMA_BIN=/data/data/com.termux/files/home/llama.cpp/build/bin/llama-server
  ```
- **`-hf` 다운로드 실패**: 허깅페이스 저장소의 Files 탭에서 `.gguf` 파일을 직접 받고, `.env`의 `LLM_MODEL=/data/data/com.termux/files/home/모델.gguf`처럼 경로를 지정하기
- **몇 시간 뒤 봇이 죽음**: 2번 폰 설정의 2, 3번 항목을 다시 확인하기. `logs/bot.log`에 재시작 기록이 찍혀 있어요.
