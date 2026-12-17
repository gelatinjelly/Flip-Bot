"""요청을 어디서 처리할지 고르는 라우터.

- local  : 폰 안의 Qwen이 바로 답함 (간단한 질문, 잡담)
- single : PC의 모델 하나가 처리 (검색·코딩·긴 설명 등 Qwen에겐 버거운 일)
- collab : PC에서 세 모델 협업 (파일·문서·발표자료 만들기)

Qwen이 판단하고, Qwen이 꺼져 있거나 이상한 답을 내면 키워드 규칙으로 대신 판단해요.
"""
from __future__ import annotations

import json
import re

import aiohttp

SLIDES_WORDS = ("발표", "슬라이드", "ppt", "pptx", "프레젠테이션", "덱")
DOC_WORDS = ("문서", "보고서", "레포트", "리포트", "기획서", "제안서", "계획서",
             "자소서", "자기소개서", "논문", "정리본", "docx", "파일로", "파일 만들")
SINGLE_WORDS = ("코드", "검색", "찾아", "분석", "번역", "요약", "디버그", "에러", "오류",
                "비교", "최신", "뉴스")

ROUTES = ("local", "single", "collab")
KINDS = ("answer", "doc", "slides")

SYSTEM = (
    "너는 요청 분류기야. 사용자의 요청을 보고 JSON 한 줄만 출력해.\n"
    '형식: {"route": "local|single|collab", "kind": "answer|doc|slides"}\n'
    "- local: 인사, 잡담, 한두 문장으로 답할 간단한 질문\n"
    "- single: 코딩, 검색, 분석, 번역, 긴 설명처럼 큰 모델 하나가 필요한 일\n"
    "- collab: 문서·보고서·발표자료·파일을 만들어 달라는 요청\n"
    "- kind: 발표자료면 slides, 문서·파일이면 doc, 그 외 answer\n"
    "설명 없이 JSON만."
)


def heuristic(text: str) -> dict:
    t = text.lower()
    if any(w in t for w in SLIDES_WORDS):
        return {"route": "collab", "kind": "slides", "by": "rule"}
    if any(w in t for w in DOC_WORDS):
        return {"route": "collab", "kind": "doc", "by": "rule"}
    if any(w in t for w in SINGLE_WORDS) or len(text) > 120:
        return {"route": "single", "kind": "answer", "by": "rule"}
    return {"route": "local", "kind": "answer", "by": "rule"}


def parse(raw: str) -> dict | None:
    """Qwen 출력에서 JSON을 꺼내 검증. 실패하면 None."""
    raw = re.sub(r"<think>.*?</think>", "", raw, flags=re.S)
    m = re.search(r"\{.*?\}", raw, flags=re.S)
    if not m:
        return None
    try:
        d = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    route, kind = d.get("route"), d.get("kind", "answer")
    if route not in ROUTES:
        return None
    if kind not in KINDS:
        kind = "answer"
    # 모순 정리: collab인데 answer면 doc으로, collab 아닌데 doc/slides면 answer로
    if route == "collab" and kind == "answer":
        kind = "doc"
    if route != "collab" and kind != "answer":
        kind = "answer"
    return {"route": route, "kind": kind, "by": "qwen"}


async def classify(text: str, llm_url: str | None, enabled: bool = True,
                   timeout: float = 25.0) -> dict:
    rule = heuristic(text)
    if not (enabled and llm_url):
        return rule
    body = {
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": text[:1000]}],
        "max_tokens": 40,
        "temperature": 0,
        "chat_template_kwargs": {"enable_thinking": False},
    }
    try:
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as s:
            async with s.post(llm_url.rstrip("/") + "/v1/chat/completions", json=body) as r:
                if r.status != 200:
                    return rule
                data = await r.json()
        raw = data["choices"][0]["message"]["content"] or ""
    except Exception:
        return rule
    got = parse(raw)
    if got is None:
        return rule
    # 키워드가 확실히 '만들기'를 가리키면 Qwen이 놓쳐도 협업으로 (작은 모델 보정)
    if rule["route"] == "collab" and got["route"] != "collab":
        return {**rule, "by": "rule(보정)"}
    return got
