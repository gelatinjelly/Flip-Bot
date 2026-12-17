"""가짜 PC 워커 — 진짜 PC 워커를 만들기 전에 플립 봇을 시험해보는 용도.

docs/PC_API.md 규격대로 응답하고, 협업 단계를 흉내 내서 몇 초 뒤 결과 파일을 만들어요.
프롬프트에 "승인"이 들어가면 중간에 승인 요청을 띄우고, "실패"가 들어가면 실패로 끝나요.

실행 (PC나 폰 Termux 어디서든):
    MOCK_TOKEN=test123 python tools/mock_worker.py --port 8765
"""
from __future__ import annotations

import argparse
import asyncio
import os
import secrets
from datetime import datetime, timedelta, timezone

from aiohttp import web

KST = timezone(timedelta(hours=9))
TOKEN = os.getenv("MOCK_TOKEN", "test123")
STEP = float(os.getenv("MOCK_STEP_SEC", "1.5"))
JOBS: dict[str, dict] = {}
FILES: dict[str, dict[str, bytes]] = {}
EVENTS: dict[str, asyncio.Event] = {}


def now() -> str:
    return datetime.now(KST).isoformat(timespec="seconds")


def add_log(job, msg, stage=None):
    job["log"].append({"ts": now(), "msg": msg})
    if stage:
        job["stage"] = stage


@web.middleware
async def auth(request, handler):
    if request.headers.get("Authorization") != f"Bearer {TOKEN}":
        return web.json_response({"error": "토큰이 틀렸어요"}, status=401)
    return await handler(request)


async def run_job(jid: str):
    job = JOBS[jid]
    prompt = job["prompt"]
    try:
        job["status"] = "running"
        if job["mode"] == "single":
            add_log(job, f"{job['model'] if job['model'] != 'auto' else 'claude'}에게 전달", "생성 중")
            await asyncio.sleep(STEP)
            job["result"] = f"(가짜 답변) '{prompt[:50]}'에 대한 답이에요."
            job["status"] = "done"
            return

        add_log(job, "초안 작성 시작 (claude, gpt, gemini)", "초안")
        await asyncio.sleep(STEP)
        add_log(job, "초안 3개 완료 → 익명화 (A, B, C)", "익명화")
        await asyncio.sleep(STEP)
        for rnd in (1, 2):
            add_log(job, f"토론 {rnd}라운드: 유지 11문장 / 수정 4문장", f"토론 {rnd}라운드")
            await asyncio.sleep(STEP)

        if "승인" in prompt:
            ap_id = "ap" + secrets.token_hex(3)
            job["approval"] = {"id": ap_id, "action": "pip install python-pptx",
                               "reason": "슬라이드 변환에 필요한 패키지예요"}
            job["status"] = "waiting_approval"
            add_log(job, "패키지 설치 승인 대기", "승인 대기")
            EVENTS[jid] = asyncio.Event()
            await EVENTS[jid].wait()
            decision = job.pop("_decision")
            job["approval"] = None
            job["status"] = "running"
            if decision != "approve":
                add_log(job, "설치 거부됨 → Markdown으로만 제출")

        if "실패" in prompt:
            raise RuntimeError("테스트용 실패")

        add_log(job, "최종본 종합 + 변환", "변환")
        await asyncio.sleep(STEP)
        name = "slides.md" if job["kind"] == "slides" else "document.md"
        body = f"# {prompt[:60]}\n\n(가짜 결과물)\n\n- 생성 시각 {now()}\n".encode()
        FILES[jid] = {name: body}
        job["files"] = [{"name": name, "size": len(body), "url": None,
                         "path": f"D:/agent/jobs/{jid}/{name}"}]
        if "큰파일" in prompt:
            FILES[jid]["big.pptx"] = b"0" * (12 * 1024 * 1024)
            job["files"].append({"name": "big.pptx", "size": 12 * 1024 * 1024,
                                 "url": None, "path": f"D:/agent/jobs/{jid}/big.pptx"})
        job["scores"] = {"claude": 0.42, "gpt": 0.33, "gemini": 0.25}
        add_log(job, "완료", "완료")
        job["status"] = "done"
    except asyncio.CancelledError:
        job["status"] = "cancelled"
        add_log(job, "취소됨")
    except Exception as e:
        job["status"] = "failed"
        job["error"] = str(e)


def public(job):
    return {k: v for k, v in job.items() if not k.startswith("_")}


async def health(_):
    active = sum(j["status"] not in ("done", "failed", "cancelled") for j in JOBS.values())
    return web.json_response({"ok": True, "version": "mock",
                              "agents": {"claude": True, "gpt": True, "gemini": True},
                              "queue": active})


async def create(request):
    b = await request.json()
    if b.get("mode") not in ("single", "collab") or not b.get("prompt"):
        return web.json_response({"error": "mode/prompt 확인"}, status=400)
    jid = secrets.token_hex(3)
    JOBS[jid] = {"id": jid, "mode": b["mode"], "kind": b.get("kind", "answer"),
                 "model": b.get("model", "auto"), "prompt": b["prompt"],
                 "status": "queued", "stage": "대기", "log": [], "approval": None,
                 "result": None, "files": [], "scores": None, "error": None}
    JOBS[jid]["_task"] = asyncio.create_task(run_job(jid))
    return web.json_response({"id": jid, "status": "queued"}, status=201)


def _get(request):
    job = JOBS.get(request.match_info["id"])
    if not job:
        raise web.HTTPNotFound(text='{"error": "없는 작업"}', content_type="application/json")
    return job


async def get_job(request):
    return web.json_response(public(_get(request)))


async def list_jobs(request):
    jobs = [public(j) for j in JOBS.values()
            if request.query.get("active") != "1" or j["status"] not in ("done", "failed", "cancelled")]
    return web.json_response({"jobs": [{k: j[k] for k in ("id", "status", "kind", "stage")} for j in jobs]})


async def cancel(request):
    job = _get(request)
    job["_task"].cancel()
    await asyncio.sleep(0)
    return web.json_response({"id": job["id"], "status": "cancelled"})


async def approve(request):
    job = _get(request)
    b = await request.json()
    ap = job.get("approval")
    if not ap or ap["id"] != b.get("approval_id"):
        return web.json_response({"error": "대기 중인 승인이 아니에요"}, status=409)
    job["_decision"] = b.get("decision")
    EVENTS[job["id"]].set()
    return web.json_response(public(job))


async def file(request):
    job = _get(request)
    data = FILES.get(job["id"], {}).get(request.match_info["name"])
    if data is None:
        return web.json_response({"error": "파일 없음"}, status=404)
    return web.Response(body=data, content_type="application/octet-stream")


def make_app():
    app = web.Application(middlewares=[auth])
    app.router.add_get("/health", health)
    app.router.add_post("/jobs", create)
    app.router.add_get("/jobs", list_jobs)
    app.router.add_get("/jobs/{id}", get_job)
    app.router.add_post("/jobs/{id}/cancel", cancel)
    app.router.add_post("/jobs/{id}/approve", approve)
    app.router.add_get("/jobs/{id}/files/{name}", file)
    return app


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="0.0.0.0")
    ap.add_argument("--port", type=int, default=8765)
    a = ap.parse_args()
    print(f"가짜 PC 워커: http://{a.host}:{a.port}  (토큰: {TOKEN})")
    web.run_app(make_app(), host=a.host, port=a.port, print=None)
