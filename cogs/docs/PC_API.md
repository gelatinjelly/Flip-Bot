# 플립 봇 ↔ 집 PC 워커 통신 규격 (v1)

플립3 봇이 **클라이언트**, 집 PC 워커가 **서버**예요.
PC는 폰에 먼저 연락하지 않아요. 폰이 몇 초마다 작업 상태를 물어보는(폴링) 구조라서 PC 쪽은 HTTP 서버 하나만 있으면 돼요.

```
디스코드 ⇄ 플립3 봇 ──(Tailscale 사설망, HTTP)──▶ PC 워커 ──▶ claude / codex / agy CLI
```

- 주소: `.env`의 `PC_URL` (예: `http://my-pc:8765`, Tailscale MagicDNS 이름 또는 `100.x.x.x`)
- 인증: 모든 요청에 `Authorization: Bearer <PC_TOKEN>` 헤더. 틀리면 `401`
- 본문은 전부 JSON (파일 다운로드만 바이너리)
- 오류 응답: `{"error": "사람이 읽을 메시지"}` + 4xx/5xx

---

## GET /health

```json
{ "ok": true, "version": "0.1", "agents": {"claude": true, "gpt": true, "gemini": false}, "queue": 0 }
```
`agents`는 각 CLI가 로그인돼서 쓸 수 있는지 여부.

## POST /jobs — 작업 만들기

```json
{
  "mode": "single" | "collab",
  "kind": "answer" | "doc" | "slides",
  "prompt": "요청 내용",
  "model": "auto" | "claude" | "gpt" | "gemini",   // single 모드에서만 의미 있음
  "requested_by": "디스코드 사용자 ID (기록용)"
}
```
응답 `201`:
```json
{ "id": "a1b2c3", "status": "queued" }
```

## GET /jobs/{id} — 상태 조회 (폰이 5초마다 호출)

```json
{
  "id": "a1b2c3",
  "mode": "collab",
  "kind": "slides",
  "status": "queued" | "running" | "waiting_approval" | "done" | "failed" | "cancelled",
  "stage": "토론 2라운드",
  "log": [
    {"ts": "2026-12-17T08:00:01+09:00", "msg": "초안 작성 시작 (claude, gpt, gemini)"},
    {"ts": "2026-12-17T08:01:40+09:00", "msg": "초안 3개 완료 → 익명화"}
  ],
  "approval": null | { "id": "ap1", "action": "pip install python-pptx", "reason": "슬라이드 변환에 필요" },
  "result": null | "single/answer 작업의 텍스트 답",
  "files": [
    { "name": "slides.pptx", "size": 2345678, "url": null, "path": "D:/agent/jobs/a1b2c3/slides.pptx" }
  ],
  "scores": null | { "claude": 0.42, "gpt": 0.33, "gemini": 0.25 },
  "error": null | "실패 이유"
}
```

- `log`는 **계속 뒤에 추가만** 해요(앞 항목을 지우거나 바꾸지 않기). 폰은 몇 번째까지 보냈는지 기억해서 새 줄만 디코에 올려요.
- `approval`: PC가 위험한 동작(설치·삭제·외부 전송 등) 전에 멈추고 승인을 기다릴 때 채워요. 이때 `status`는 `waiting_approval`.
- `files[].url`: 파일이 커서 드라이브 등에 올렸다면 링크. 폰은 디코 첨부 한도를 넘는 파일은 다운로드하지 않고 `url`이나 `path`를 안내해요.
- `scores`: 협업 모드에서 계산한 초안 생존율(선택). 있으면 완료 메시지에 같이 표시돼요.

## POST /jobs/{id}/cancel

응답: `{"id": "a1b2c3", "status": "cancelled"}`

## POST /jobs/{id}/approve

```json
{ "approval_id": "ap1", "decision": "approve" | "deny" }
```
응답: 갱신된 작업 객체(위 GET과 같은 모양). `approval_id`가 현재 대기 중인 것과 다르면 `409`.

## GET /jobs/{id}/files/{name}

파일 바이트 그대로 (`application/octet-stream`).

## GET /jobs?active=1

```json
{ "jobs": [ {"id": "...", "status": "...", "kind": "...", "stage": "..."} ] }
```
