"""집 PC 에이전트 연동 cog.

명령
  /do 요청                → 라우터가 폰 Qwen / PC 단일 모델 / PC 협업 중에서 골라 처리
  /pc ask 질문 [모델]      → PC의 모델 하나에게 바로 맡기기
  /pc collab 종류 주제     → 세 모델 협업으로 문서·발표자료 만들기
  /pc jobs                → 진행 중인 작업 목록
  /pc cancel 작업          → 작업 취소
  /pc health              → PC 연결 상태

작업 하나마다 디코 스레드를 만들고, PC의 진행 로그를 그 스레드에 올려요.
끝나면 결과 파일을 스레드에 첨부해요. 모든 명령과 버튼은 OWNER_ID 본인만 쓸 수 있어요.
"""
from __future__ import annotations

import io
import json
import logging
import os
import re
import time
from datetime import datetime
from pathlib import Path

import aiohttp
import discord
from discord import app_commands
from discord.ext import commands, tasks

import router
from pc_client import PCClient, PCError, TooLarge

log = logging.getLogger("flipbot.agent")

FINAL = ("done", "failed", "cancelled")
KIND_KO = {"answer": "답변", "doc": "문서", "slides": "발표자료"}
KIND_EMOJI = {"answer": "💬", "doc": "📄", "slides": "📊"}
DEFAULT_FILE_LIMIT = 10 * 1024 * 1024  # DM 등 서버 정보가 없을 때
MSG_MAX = 1900


def _env_int(name: str, default: int = 0) -> int:
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _chunks(lines: list[str], limit: int = MSG_MAX) -> list[str]:
    out, cur = [], ""
    for ln in lines:
        ln = ln[:limit]
        if len(cur) + len(ln) + 1 > limit:
            out.append(cur)
            cur = ""
        cur = f"{cur}\n{ln}" if cur else ln
    if cur:
        out.append(cur)
    return out


def _fmt_size(n: int | None) -> str:
    if not n:
        return "?"
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.0f}{unit}" if unit == "B" else f"{n:.1f}{unit}"
        n /= 1024
    return f"{n:.1f}TB"


def _fmt_scores(scores: dict | None) -> str | None:
    if not scores:
        return None
    items = sorted(scores.items(), key=lambda kv: -kv[1])
    return " · ".join(f"{k} {v * 100:.0f}%" for k, v in items)


def _hhmm(ts: str | None) -> str:
    try:
        return datetime.fromisoformat(ts).strftime("%H:%M")
    except Exception:
        return "--:--"


class ApprovalView(discord.ui.View):
    """PC가 위험한 동작 전에 멈췄을 때 띄우는 승인 버튼."""

    def __init__(self, cog: "Agent", job_id: str, approval_id: str):
        super().__init__(timeout=None)
        self.cog, self.job_id, self.approval_id = cog, job_id, approval_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.cog.owner_guard(interaction)

    async def _decide(self, interaction: discord.Interaction, ok: bool):
        try:
            await self.cog.client.approve(self.job_id, self.approval_id, ok)
        except PCError as e:
            await interaction.response.send_message(f"⚠️ 전달 실패: {e}", ephemeral=True)
            return
        for item in self.children:
            item.disabled = True
        label = "✅ 승인함" if ok else "⛔ 거부함"
        await interaction.response.edit_message(
            content=f"{interaction.message.content}\n**→ {label}**", view=self)
        self.stop()

    @discord.ui.button(label="승인", style=discord.ButtonStyle.success)
    async def approve(self, interaction: discord.Interaction, _):
        await self._decide(interaction, True)

    @discord.ui.button(label="거부", style=discord.ButtonStyle.danger)
    async def deny(self, interaction: discord.Interaction, _):
        await self._decide(interaction, False)


class CollabConfirmView(discord.ui.View):
    """/do 가 협업으로 분류했을 때, 크레딧을 쓰기 전에 한 번 확인."""

    def __init__(self, cog: "Agent", text: str, kind: str):
        super().__init__(timeout=180)
        self.cog, self.text, self.kind = cog, text, kind

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.cog.owner_guard(interaction)

    async def _go(self, interaction: discord.Interaction, mode: str, note: str):
        await interaction.response.edit_message(content=note, view=None)
        self.stop()
        if mode:
            kind = self.kind if mode == "collab" else "answer"
            await self.cog.submit(interaction, mode, kind, self.text)

    @discord.ui.button(label="협업으로 진행", style=discord.ButtonStyle.primary)
    async def collab(self, interaction: discord.Interaction, _):
        await self._go(interaction, "collab", f"🤝 협업 모드로 {KIND_KO[self.kind]} 만들게요.")

    @discord.ui.button(label="모델 하나로", style=discord.ButtonStyle.secondary)
    async def single(self, interaction: discord.Interaction, _):
        await self._go(interaction, "single", "🧩 모델 하나로 처리할게요.")

    @discord.ui.button(label="취소", style=discord.ButtonStyle.danger)
    async def cancel(self, interaction: discord.Interaction, _):
        await self._go(interaction, "", "취소했어요.")


class Agent(commands.Cog):
    pc = app_commands.Group(name="pc", description="집 PC 에이전트 (Claude·GPT·Gemini)")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.owner_id = _env_int("OWNER_ID")
        self.client = PCClient(os.getenv("PC_URL", "http://127.0.0.1:8765"),
                               os.getenv("PC_TOKEN", ""))
        self.llm_url = os.getenv("LLM_URL") or f"http://127.0.0.1:{os.getenv('LLM_PORT', '8080')}"
        self.llm_enabled = os.getenv("LLM_ENABLED", "1") == "1"
        self.state_path = Path(os.getenv("AGENT_STATE", "data/agent_jobs.json"))
        self.jobs: dict[str, dict] = {}
        self.posted_approvals: set[str] = set()  # 일부러 저장 안 함 → 재시작하면 다시 띄움
        self.poller.change_interval(seconds=max(2, _env_int("AGENT_POLL_SEC", 5)))

    # ---------- 수명 ----------
    async def cog_load(self):
        self._load_state()
        await self.client.start()
        self.poller.start()

    async def cog_unload(self):
        self.poller.cancel()
        await self.client.close()

    def _load_state(self):
        try:
            self.jobs = json.loads(self.state_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.jobs = {}
        except Exception:
            log.exception("작업 상태 파일을 읽지 못했어요. 새로 시작해요.")
            self.jobs = {}

    def _save_state(self):
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.jobs, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.state_path)

    # ---------- 권한 ----------
    async def owner_guard(self, interaction: discord.Interaction) -> bool:
        if self.owner_id and interaction.user.id == self.owner_id:
            return True
        msg = ("이 봇의 PC 명령은 주인만 쓸 수 있어요." if self.owner_id
               else "`.env`에 OWNER_ID가 없어서 PC 명령을 막아뒀어요.")
        if not interaction.response.is_done():
            await interaction.response.send_message(msg, ephemeral=True)
        return False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await self.owner_guard(interaction)

    # ---------- 작업 제출 ----------
    async def submit(self, interaction: discord.Interaction, mode: str, kind: str,
                     text: str, model: str = "auto", note: str = ""):
        if not interaction.response.is_done():
            await interaction.response.defer(thinking=True)
        try:
            job = await self.client.create_job(mode, kind, text, model, str(interaction.user.id))
        except PCError as e:
            await interaction.followup.send(f"⚠️ PC에 작업을 못 넘겼어요: {e}")
            return None
        jid = job["id"]
        head = f"{KIND_EMOJI.get(kind, '🛠')} **{KIND_KO.get(kind, kind)}** 작업 접수 `#{jid}`"
        if mode == "collab":
            head += " · 🤝 협업 모드"
        elif model != "auto":
            head += f" · {model}"
        if note:
            head += f"\n-# {note}"
        preview = text if len(text) <= 300 else text[:300] + "…"
        msg = await interaction.followup.send(f"{head}\n> {preview}", wait=True)

        channel_id = msg.channel.id
        try:
            thread = await msg.create_thread(
                name=f"{KIND_EMOJI.get(kind, '')} {text[:60]}".strip()[:100],
                auto_archive_duration=1440)
            channel_id = thread.id
            await thread.send("진행 상황을 여기에 올릴게요.")
        except (discord.HTTPException, AttributeError, ValueError):
            pass  # DM이거나 스레드 권한이 없으면 같은 채널에 올림

        self.jobs[jid] = {"channel_id": channel_id, "log_idx": 0, "fail": 0,
                          "mode": mode, "kind": kind, "prompt": text[:200],
                          "created": int(time.time())}
        self._save_state()
        return jid

    # ---------- 폴링 ----------
    @tasks.loop(seconds=5)
    async def poller(self):
        if not self.jobs:
            return
        for jid in list(self.jobs):
            try:
                await self._poll_job(jid)
            except Exception:
                log.exception("작업 %s 폴링 중 오류", jid)
        self._save_state()

    @poller.before_loop
    async def _wait_ready(self):
        await self.bot.wait_until_ready()

    async def _channel(self, channel_id: int):
        ch = self.bot.get_channel(channel_id)
        if ch is None:
            try:
                ch = await self.bot.fetch_channel(channel_id)
            except discord.HTTPException:
                return None
        return ch

    async def _poll_job(self, jid: str):
        st = self.jobs[jid]
        ch = await self._channel(st["channel_id"])
        try:
            job = await self.client.get_job(jid)
        except PCError as e:
            if e.status == 404:
                if ch:
                    await ch.send(f"⚠️ PC에서 작업 `#{jid}`을 찾을 수 없어요 (PC 재시작?). 추적을 멈출게요.")
                self.jobs.pop(jid, None)
                return
            st["fail"] = st.get("fail", 0) + 1
            if st["fail"] == 3 and ch:
                await ch.send(f"📡 PC 연결이 끊겼어요: {e}\n다시 연결되면 이어서 알려줄게요.")
            return
        if st.get("fail", 0) >= 3 and ch:
            await ch.send("📡 PC 다시 연결됨.")
        st["fail"] = 0
        if ch is None:
            return

        logs = job.get("log") or []
        new = logs[st.get("log_idx", 0):]
        if new:
            lines = [f"`{_hhmm(x.get('ts'))}` {x.get('msg', '')}" for x in new]
            for part in _chunks(lines):
                await ch.send(part)
            st["log_idx"] = len(logs)

        ap = job.get("approval")
        if job.get("status") == "waiting_approval" and ap and ap.get("id") not in self.posted_approvals:
            self.posted_approvals.add(ap["id"])
            text = (f"<@{self.owner_id}> 🔐 **승인이 필요해요** (`#{jid}`)\n"
                    f"동작: `{str(ap.get('action', '?'))[:500]}`")
            if ap.get("reason"):
                text += f"\n이유: {str(ap['reason'])[:500]}"
            await ch.send(text, view=ApprovalView(self, jid, ap["id"]))

        if job.get("status") in FINAL:
            await self._finish(ch, jid, job)
            self.jobs.pop(jid, None)

    async def _finish(self, ch, jid: str, job: dict):
        status = job["status"]
        ping = f"<@{self.owner_id}>" if self.owner_id else ""
        if status == "cancelled":
            await ch.send(f"🛑 작업 `#{jid}` 취소됨.")
            return
        if status == "failed":
            await ch.send(f"{ping} ❌ 작업 `#{jid}` 실패: {job.get('error') or '이유 없음'}")
            return

        head = f"{ping} ✅ 작업 `#{jid}` 완료"
        scores = _fmt_scores(job.get("scores"))
        if scores:
            head += f"\n📈 초안 생존율: {scores}"
        await ch.send(head)

        result = job.get("result")
        if result:
            if len(result) <= MSG_MAX:
                await ch.send(result)
            else:
                await ch.send("답이 길어서 파일로 보내요.",
                              file=discord.File(io.BytesIO(result.encode()), f"answer_{jid}.md"))

        guild = getattr(ch, "guild", None)
        limit = getattr(guild, "filesize_limit", None) or DEFAULT_FILE_LIMIT
        for f in job.get("files") or []:
            name = f.get("name", "file")
            size = f.get("size")
            if size and size > limit:
                await ch.send(self._too_big_text(name, size, limit, f))
                continue
            try:
                data = await self.client.download(jid, name, limit)
            except TooLarge:
                await ch.send(self._too_big_text(name, size, limit, f))
                continue
            except PCError as e:
                await ch.send(f"⚠️ `{name}` 받기 실패: {e}")
                continue
            await ch.send(f"📎 `{name}` ({_fmt_size(len(data))})",
                          file=discord.File(io.BytesIO(data), name))

    @staticmethod
    def _too_big_text(name, size, limit, f) -> str:
        t = f"📦 `{name}`({_fmt_size(size)})는 디코 첨부 한도({_fmt_size(limit)})보다 커요."
        if f.get("url"):
            t += f"\n링크: {f['url']}"
        elif f.get("path"):
            t += f"\nPC 경로: `{f['path']}`"
        return t

    # ---------- 폰 Qwen ----------
    async def _qwen(self, text: str, max_tokens: int = 600) -> str | None:
        if not self.llm_enabled:
            return None
        llm = self.bot.get_cog("LLM")
        try:
            if llm and hasattr(llm, "chat"):
                data = await llm.chat(text)  # 기존 cogs/llm.py 재사용
            else:
                body = {"messages": [{"role": "user", "content": text}], "max_tokens": max_tokens,
                        "chat_template_kwargs": {"enable_thinking": False}}
                async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=180)) as s:
                    async with s.post(self.llm_url + "/v1/chat/completions", json=body) as r:
                        data = await r.json()
            content = data["choices"][0]["message"]["content"] or ""
        except Exception:
            log.exception("Qwen 호출 실패")
            return None
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
        return content or None

    # ---------- 명령 ----------
    @app_commands.command(name="do", description="알아서 처리: 폰 Qwen / PC 모델 하나 / PC 세 모델 협업")
    @app_commands.describe(요청="하고 싶은 일")
    async def do(self, interaction: discord.Interaction, 요청: str):
        await interaction.response.defer(thinking=True)
        r = await router.classify(요청, self.llm_url, self.llm_enabled)
        why = f"분류: {r['route']} ({r['by']})"

        if r["route"] == "local":
            answer = await self._qwen(요청)
            if answer:
                e = discord.Embed(description=answer[:4000], color=discord.Color.blurple())
                e.set_footer(text=f"📱 폰 Qwen · {why}")
                await interaction.followup.send(embed=e)
                return
            r = {"route": "single", "kind": "answer", "by": r["by"] + "→Qwen 꺼짐"}
            why = f"분류: single ({r['by']})"

        if r["route"] == "single":
            await self.submit(interaction, "single", "answer", 요청, note=why)
            return

        await interaction.followup.send(
            f"🤝 **{KIND_KO[r['kind']]}** 만들기로 보여요. 세 모델 협업으로 할까요?\n-# {why}",
            view=CollabConfirmView(self, 요청, r["kind"]))

    @pc.command(name="ask", description="PC의 모델 하나에게 바로 맡기기")
    @app_commands.describe(질문="물어볼 내용", 모델="기본은 auto (PC가 고름)")
    @app_commands.choices(모델=[app_commands.Choice(name=n, value=n)
                              for n in ("auto", "claude", "gpt", "gemini")])
    async def ask(self, interaction: discord.Interaction, 질문: str,
                  모델: app_commands.Choice[str] | None = None):
        await self.submit(interaction, "single", "answer", 질문, 모델.value if 모델 else "auto")

    @pc.command(name="collab", description="세 모델 협업으로 문서·발표자료 만들기")
    @app_commands.describe(종류="만들 것", 주제="주제와 요구사항 (분량, 대상, 톤 등)")
    @app_commands.choices(종류=[app_commands.Choice(name="문서", value="doc"),
                              app_commands.Choice(name="발표자료", value="slides")])
    async def collab(self, interaction: discord.Interaction,
                     종류: app_commands.Choice[str], 주제: str):
        await self.submit(interaction, "collab", 종류.value, 주제)

    @pc.command(name="jobs", description="진행 중인 작업 목록")
    async def jobs_cmd(self, interaction: discord.Interaction):
        if not self.jobs:
            await interaction.response.send_message("진행 중인 작업이 없어요.", ephemeral=True)
            return
        lines = [f"`#{jid}` {KIND_EMOJI.get(s['kind'], '')} {s['prompt'][:50]} → <#{s['channel_id']}>"
                 for jid, s in self.jobs.items()]
        await interaction.response.send_message("\n".join(lines)[:MSG_MAX], ephemeral=True)

    @pc.command(name="cancel", description="작업 취소")
    @app_commands.describe(작업="취소할 작업")
    async def cancel(self, interaction: discord.Interaction, 작업: str):
        jid = 작업.lstrip("#")
        try:
            await self.client.cancel(jid)
        except PCError as e:
            await interaction.response.send_message(f"⚠️ 취소 실패: {e}", ephemeral=True)
            return
        await interaction.response.send_message(f"🛑 `#{jid}` 취소 요청 보냄.", ephemeral=True)

    @cancel.autocomplete("작업")
    async def _cancel_ac(self, interaction: discord.Interaction, current: str):
        return [app_commands.Choice(name=f"#{jid} {s['prompt'][:80]}"[:100], value=jid)
                for jid, s in self.jobs.items() if current in jid or current in s["prompt"]][:25]

    @pc.command(name="health", description="집 PC 연결 상태")
    async def health(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        t0 = time.monotonic()
        try:
            h = await self.client.health()
        except PCError as e:
            await interaction.followup.send(f"🔴 PC 연결 안 됨: {e}", ephemeral=True)
            return
        ms = (time.monotonic() - t0) * 1000
        agents = h.get("agents") or {}
        ag = " · ".join(f"{'🟢' if ok else '🔴'} {name}" for name, ok in agents.items()) or "정보 없음"
        await interaction.followup.send(
            f"🟢 PC 연결됨 ({ms:.0f}ms) · 대기 {h.get('queue', '?')}건\n{ag}", ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Agent(bot))
