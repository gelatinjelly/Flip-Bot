# FlipBot 확장 — 집 PC 에이전트 연동

기존 flipbot(상태 감시 + 폰 Qwen)에 **집 PC로 작업을 넘기는 기능**을 붙이는 추가 모듈이에요.

```
디스코드 ⇄ 플립3 봇 ─┬─ 폰 Qwen (간단한 질문, 요청 분류)
                     └─(Tailscale, HTTP)─▶ 집 PC 워커 ─▶ claude / codex / agy CLI
```

## 명령어

| 명령 | 하는 일 |
|---|---|
| `/do 요청` | 폰 Qwen이 요청을 분류해서 알아서 처리. 간단한 건 폰이 바로 답하고, 큰 모델이 필요하면 PC 모델 하나에게, 문서·발표자료 만들기면 **협업할지 버튼으로 물어봄** |
| `/pc ask 질문 [모델]` | PC의 모델 하나에게 바로 맡기기 (auto / claude / gpt / gemini) |
| `/pc collab 종류 주제` | 세 모델 협업으로 문서·발표자료 만들기 |
| `/pc jobs` | 진행 중인 작업 목록 (스레드 링크 포함) |
| `/pc cancel 작업` | 작업 취소 (자동완성 지원) |
| `/pc health` | PC 연결 상태, 응답 속도, CLI별 로그인 상태 |

- 작업마다 **스레드**가 생기고 PC의 진행 로그가 거기에 올라와요.
- PC가 설치·삭제 같은 동작 전에 멈추면 **승인/거부 버튼**이 떠요.
- 끝나면 결과 파일을 스레드에 첨부해요. 서버 첨부 한도를 넘는 파일은 PC 경로나 링크로 안내해요.
- 모든 명령과 버튼은 `OWNER_ID` 본인만 쓸 수 있어요. 다른 사람이 누르면 거절돼요.
- 봇이 재시작돼도 `data/agent_jobs.json`에 진행 중 작업을 기억해서 이어서 추적해요.

## 설치

### 1. 파일 복사

zip 안의 파일을 기존 `~/flipbot`에 덮어쓰지 않고 **추가**로 넣어요:

```
flipbot/
├─ pc_client.py        ← 새 파일
├─ router.py           ← 새 파일
├─ cogs/agent.py       ← 새 파일
├─ tools/mock_worker.py← 새 파일 (테스트용 가짜 PC)
└─ docs/PC_API.md      ← PC 워커가 지켜야 할 통신 규격
```

### 2. `bot.py`에 cog 등록

`bot.py`에서 `cogs.status`, `cogs.llm`을 불러오는 부분을 찾아서 `cogs.agent`를 하나 더 추가해요.
예를 들어 이런 식으로 돼 있다면:

```python
for ext in ("cogs.status", "cogs.llm"):
    await bot.load_extension(ext)
```
→ `("cogs.status", "cogs.llm", "cogs.agent")`

### 3. `.env`에 추가

```bash
# 집 PC 워커 주소 (Tailscale MagicDNS 이름이나 100.x.x.x)
PC_URL=http://my-pc:8765
# PC 워커와 같은 값으로. 만들기: python -c "import secrets;print(secrets.token_urlsafe(24))"
PC_TOKEN=여기에_긴_랜덤_문자열
# 진행 상황 확인 주기(초)
AGENT_POLL_SEC=5
```
`OWNER_ID`, `LLM_ENABLED`는 기존 값을 그대로 써요. **`OWNER_ID`가 비어 있으면 PC 명령은 전부 막혀요.**

`.gitignore`에 `data/` 한 줄 추가해 두세요.

### 4. 디스코드 봇 권한

스레드와 파일 첨부를 쓰니까 봇 역할에 아래 권한이 있어야 해요 (서버 설정 → 역할 → 봇 역할):

- 공개 스레드 만들기 (Create Public Threads)
- 스레드에서 메시지 보내기 (Send Messages in Threads)
- 파일 첨부 (Attach Files)

슬래시 명령이 새로 생겼으니 봇을 재시작하면 `/do`, `/pc`가 나타나요 (안 보이면 디코 앱 새로고침).

### 5. Tailscale 연결

1. 플립3에 **Tailscale 앱** 설치 → 로그인 (Termux도 이 VPN을 그대로 타요)
2. PC에도 Tailscale 설치 → 같은 계정으로 로그인
3. Tailscale 관리 페이지에서 PC 이름 확인 → `PC_URL`에 넣기
4. 플립3 배터리 설정에서 Tailscale 앱도 **절전 예외 + 제한 없음**으로 (안 그러면 밤에 끊겨요)

## PC 없이 먼저 시험해보기

진짜 PC 워커를 만들기 전에 **가짜 워커**로 디코 흐름을 확인할 수 있어요. Termux 창을 하나 더 열고:

```bash
cd ~/flipbot
MOCK_TOKEN=test123 python tools/mock_worker.py --port 8765
```
`.env`를 `PC_URL=http://127.0.0.1:8765`, `PC_TOKEN=test123`으로 바꾸고 봇 재시작 → 디코에서:

| 입력 | 확인할 것 |
|---|---|
| `/pc health` | 🟢 연결됨 |
| `/pc collab 발표자료 캡스톤 발표` | 스레드 생성 → 단계 로그 → 완료 + `slides.md` 첨부 + 생존율 |
| `/pc collab 문서 승인 테스트` | 중간에 승인 버튼 뜸 → 누르면 이어서 진행 |
| `/pc collab 문서 큰파일 테스트` | 12MB 파일은 첨부 대신 PC 경로 안내 |
| `/pc collab 문서 실패 테스트` | ❌ 실패 메시지 |
| `/do 다음주 발표 슬라이드 만들어줘` | 협업 확인 버튼 |
| `/do 안녕` | 폰 Qwen이 바로 답함 |

가짜 워커를 끄고 기다리면 15초쯤 뒤 "PC 연결이 끊겼어요", 다시 켜면 "다시 연결됨"이 떠요.

## 다음 단계

PC 워커는 `docs/PC_API.md` 규격만 지키면 어떤 언어로 만들어도 돼요. 이 규격대로 PC 쪽에서
초안 → 익명화 → 토론 → 종합 → 변환 흐름을 구현하면 이 봇은 수정 없이 그대로 연결돼요.
