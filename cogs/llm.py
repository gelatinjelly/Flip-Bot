"""4번: 폰 안에서 도는 Qwen(llama.cpp llama-server) 연동.

llama-server 는 OpenAI 호환 API(/v1/chat/completions)를 제공한다.
매 요청마다 속도(tok/s)와 배터리 온도 변화를 logs/llm_bench.csv 에 기록한다.
"""
import asyncio
import csv
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands

import device

log = logging.getLogger("flipbot.llm")

THINK_RE = re.compile(r"<think>.*?</think>", re.S)
BENCH_FIELDS = [
    "time", "model", "prompt_tokens", "completion_tokens",
    "prompt_tps", "gen_tps", "elapsed_s", "temp_before", "temp_after", "plugged",
]


class LLM(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.url = os.getenv("LLM_URL", "http://127.0.0.1:8080").rstrip("/")
        self.max_tokens = int(os.getenv("LLM_MAX_TOKENS", "512"))
        self.temp_crit = float(os.getenv("TEMP_CRIT", "45"))
        self.system_prompt = os.getenv(
            "LLM_SYSTEM_PROMPT",
            "너는 갤럭시 Z 플립3 안에서 돌아가는 작은 어시스턴트야. 한국어로 간결하고 정확하게 답해.",
        )
        self.bench_path = Path(os.getenv("BENCH_CSV", "logs/llm_bench.csv"))
        self.lock = asyncio.Lock()   # 폰 하나라 한 번에 한 요청만
        self.pending = 0
        self.session: aiohttp.ClientSession | None = None
        self.last_run: dict | None = None

    async def cog_load(self):
        self.session = aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=600))

    async def cog_unload(self):
        if self.session:
            await self.session.close()

    # ---------- llama-server 통신 ----------
    async def health_text(self) -> str:
        try:
            async with self.session.get(
                f"{self.url}/health", timeout=aiohttp.ClientTimeout(total=3)
            ) as r:
                if r.status == 200:
                    return "🟢 준비됨"
                if r.status == 503:
                    return "🟡 모델 로딩 중"
                return f"🔴 HTTP {r.status}"
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return "🔴 꺼져 있음"

    async def model_name(self) -> str:
        if os.getenv("LLM_NAME"):
            return os.getenv("LLM_NAME")
        try:
            async with self.session.get(
                f"{self.url}/v1/models", timeout=aiohttp.ClientTimeout(total=3)
            ) as r:
                data = await r.json()
                name = data["data"][0]["id"]
                return Path(name).name.removesuffix(".gguf")
        except Exception:
            return "unknown"

    async def chat(self, prompt: str) -> dict:
        payload = {
            "messages": [
                {"role": "system", "content": self.system_prompt},
                {"role": "user", "content": prompt},
            ],
            "max_tokens": self.max_tokens,
            # Qwen3.5 non-thinking 권장 샘플링
            "temperature": 0.7,
            "top_p": 0.8,
            "top_k": 20,
            # 2B는 thinking 모드에서 루프에 빠지기 쉬워서 명시적으로 끈다
            "chat_template_kwargs": {"enable_thinking": False},
            "stream": False,
        }
        async with self.session.post(f"{self.url}/v1/chat/completions", json=payload) as r:
            if r.status != 200:
                raise RuntimeError(f"HTTP {r.status}: {(await r.text())[:200]}")
            return await r.json()

    def write_bench(self, row: dict):
        self.bench_path.parent.mkdir(parents=True, exist_ok=True)
        new = not self.bench_path.exists()
        with self.bench_path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=BENCH_FIELDS)
            if new:
                w.writeheader()
            w.writerow(row)

    # ---------- /ask ----------
    @app_commands.command(name="ask", description="폰 안의 Qwen에게 질문하기")
    @app_commands.describe(prompt="질문 내용")
    async def ask(self, interaction: discord.Interaction, prompt: str):
        await interaction.response.defer(thinking=True)

        before = await device.battery_status()
        t_before = float(before["temperature"]) if before else None
        if t_before is not None and t_before >= self.temp_crit:
            await interaction.followup.send(
                f"🔥 배터리 {t_before:.1f}°C라서 LLM은 잠깐 쉬는 중이에요. 식으면 다시 물어봐 주세요."
            )
            return

        ahead = self.pending
        self.pending += 1
        try:
            if ahead:
                await interaction.edit_original_response(content=f"⏳ 앞 요청 처리 중… (대기 {ahead}건)")
            async with self.lock:
                start = time.perf_counter()
                try:
                    data = await self.chat(prompt)
                except Exception as e:
                    log.exception("chat failed")
                    await interaction.edit_original_response(
                        content=f"⚠️ LLM 서버 오류: `{e}`\n`/status`로 LLM 서버 상태를 확인해 보세요."
                    )
                    return
                elapsed = time.perf_counter() - start
        finally:
            self.pending -= 1

        answer = THINK_RE.sub("", data["choices"][0]["message"]["content"] or "").strip() or "(빈 응답)"
        usage = data.get("usage", {})
        timings = data.get("timings", {})
        gen_tps = timings.get("predicted_per_second")
        prompt_tps = timings.get("prompt_per_second")
        if not gen_tps and usage.get("completion_tokens"):
            # timings 가 없는 버전이면 전체 시간 기준으로 대략 계산
            gen_tps = usage["completion_tokens"] / elapsed

        after = await device.battery_status()
        t_after = float(after["temperature"]) if after else None
        model = await self.model_name()

        row = {
            "time": datetime.now().isoformat(timespec="seconds"),
            "model": model,
            "prompt_tokens": usage.get("prompt_tokens"),
            "completion_tokens": usage.get("completion_tokens"),
            "prompt_tps": round(prompt_tps, 2) if prompt_tps else None,
            "gen_tps": round(gen_tps, 2) if gen_tps else None,
            "elapsed_s": round(elapsed, 2),
            "temp_before": t_before,
            "temp_after": t_after,
            "plugged": after.get("plugged") if after else None,
        }
        self.last_run = row
        try:
            self.write_bench(row)
        except OSError:
            log.exception("bench log write failed")

        footer = [model]
        if gen_tps:
            footer.append(f"생성 {gen_tps:.1f} tok/s")
        footer.append(f"{elapsed:.1f}초")
        if t_before is not None and t_after is not None:
            footer.append(f"배터리 {t_before:.1f}→{t_after:.1f}°C")

        title = prompt if len(prompt) <= 250 else prompt[:247] + "…"
        e = discord.Embed(title=title, description=answer[:4000], color=discord.Color.blurple())
        e.set_footer(text=" · ".join(footer))
        await interaction.edit_original_response(content=None, embed=e)

    # ---------- /llm ----------
    @app_commands.command(name="llm", description="LLM 서버 상태와 마지막 측정값")
    async def llm(self, interaction: discord.Interaction):
        await interaction.response.defer()
        e = discord.Embed(title="🧠 온디바이스 LLM", color=discord.Color.blurple())
        e.add_field(name="상태", value=await self.health_text(), inline=True)
        e.add_field(name="모델", value=await self.model_name(), inline=True)
        e.add_field(name="대기", value=f"{self.pending}건", inline=True)
        if self.last_run:
            r = self.last_run
            e.add_field(
                name="마지막 요청",
                value=(
                    f"생성 {r['gen_tps']} tok/s · 프롬프트 {r['prompt_tps']} tok/s\n"
                    f"출력 {r['completion_tokens']} 토큰 · {r['elapsed_s']}초\n"
                    f"배터리 {r['temp_before']}→{r['temp_after']}°C"
                ),
                inline=False,
            )
        await interaction.followup.send(embed=e)


async def setup(bot: commands.Bot):
    await bot.add_cog(LLM(bot))
