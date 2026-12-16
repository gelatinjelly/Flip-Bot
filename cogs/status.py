"""1번: 폰 상태 감시 — /status 명령 + 백그라운드 경고(온도, 충전 끊김, 배터리 부족)."""
import logging
import os
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

import device

log = logging.getLogger("flipbot.status")

HYSTERESIS = 2.0  # 경고 해제는 기준보다 2°C 내려가야 (알림 도배 방지)


class Status(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.started = time.time()
        self.temp_warn = float(os.getenv("TEMP_WARN", "42"))
        self.temp_crit = float(os.getenv("TEMP_CRIT", "45"))
        self.low_battery = int(os.getenv("LOW_BATTERY", "20"))
        self.alert_channel_id = int(os.getenv("ALERT_CHANNEL_ID") or 0)
        self.owner_id = int(os.getenv("OWNER_ID") or 0)

        self.level = 0          # 0 정상 / 1 주의 / 2 위험
        self.was_plugged = None
        self.low_alerted = False
        self.last: dict | None = None  # 마지막 배터리 측정값 (LLM 쪽에서도 참고)

        self.monitor.change_interval(seconds=int(os.getenv("MONITOR_INTERVAL", "60")))

    async def cog_load(self):
        self.monitor.start()

    async def cog_unload(self):
        self.monitor.cancel()

    # ---------- 알림 ----------
    async def send_alert(self, text: str):
        mention = f"<@{self.owner_id}> " if self.owner_id else ""
        try:
            if self.alert_channel_id:
                ch = self.bot.get_channel(self.alert_channel_id) or await self.bot.fetch_channel(
                    self.alert_channel_id
                )
                await ch.send(mention + text)
            elif self.owner_id:
                user = await self.bot.fetch_user(self.owner_id)
                await user.send(text)
            else:
                log.warning("알림 대상 없음(ALERT_CHANNEL_ID/OWNER_ID): %s", text)
        except discord.HTTPException as e:
            log.error("알림 전송 실패: %s", e)

    def temp_level(self, temp: float) -> int:
        if temp >= self.temp_crit or (self.level == 2 and temp > self.temp_crit - HYSTERESIS):
            return 2
        if temp >= self.temp_warn or (self.level >= 1 and temp > self.temp_warn - HYSTERESIS):
            return 1
        return 0

    async def check(self, b: dict):
        """측정값 하나를 보고 필요한 알림을 보낸다. (테스트하기 쉽게 루프와 분리)"""
        self.last = b
        temp = float(b.get("temperature", 0))
        pct = int(b.get("percentage", 100))
        plugged = device.is_plugged(b)

        # 온도
        new = self.temp_level(temp)
        if new > self.level:
            if new == 2:
                await self.send_alert(
                    f"🔥 **배터리 {temp:.1f}°C — 위험** (기준 {self.temp_crit:.0f}°C)\n"
                    "LLM 요청을 잠시 막아요. 폰을 펼쳐서 시원한 곳에 두세요."
                )
            else:
                await self.send_alert(f"🌡️ 배터리 {temp:.1f}°C — 주의 (기준 {self.temp_warn:.0f}°C)")
        elif new == 0 and self.level > 0:
            await self.send_alert(f"✅ 배터리 온도 정상 복귀: {temp:.1f}°C")
        self.level = new

        # 충전 연결 상태
        if self.was_plugged is True and not plugged:
            await self.send_alert(f"🔌 **충전이 끊겼어요** (정전/케이블 확인) — 현재 {pct}%")
        elif self.was_plugged is False and plugged:
            await self.send_alert(f"🔌 충전 다시 연결됨 — 현재 {pct}%")
        self.was_plugged = plugged

        # 배터리 부족
        if not plugged and pct <= self.low_battery and not self.low_alerted:
            await self.send_alert(f"🪫 **배터리 {pct}%** — 곧 봇이 꺼져요!")
            self.low_alerted = True
        elif plugged or pct > self.low_battery + 5:
            self.low_alerted = False

    @tasks.loop(seconds=60)
    async def monitor(self):
        b = await device.battery_status()
        if b is None:
            log.warning("배터리 정보를 못 읽음 (Termux:API 앱 확인)")
            return
        await self.check(b)

    @monitor.before_loop
    async def before_monitor(self):
        await self.bot.wait_until_ready()

    @monitor.error
    async def monitor_error(self, error: BaseException):
        log.exception("monitor loop error", exc_info=error)

    # ---------- /status ----------
    @app_commands.command(name="status", description="플립3 서버 상태 보기")
    async def status(self, interaction: discord.Interaction):
        await interaction.response.defer()
        b = await device.battery_status()

        if b:
            self.last = b
            temp = float(b.get("temperature", 0))
            lvl = self.temp_level(temp)
            color = [discord.Color.green(), discord.Color.orange(), discord.Color.red()][lvl]
        else:
            color = discord.Color.light_grey()

        e = discord.Embed(title="📱 Flip3 서버 상태", color=color)
        if b:
            e.add_field(name="배터리", value=f"{b.get('percentage')}%", inline=True)
            e.add_field(name="온도", value=f"{float(b.get('temperature', 0)):.1f}°C", inline=True)
            e.add_field(
                name="충전",
                value=f"{device.PLUGGED_KO.get(b.get('plugged'), b.get('plugged'))}\n"
                f"{device.STATUS_KO.get(b.get('status'), b.get('status'))}",
                inline=True,
            )
        else:
            e.add_field(name="배터리", value="읽기 실패 (Termux:API 확인)", inline=False)

        mem = device.memory_mb()
        if mem:
            total, avail = mem
            e.add_field(name="메모리", value=f"{total - avail:,} / {total:,} MB 사용", inline=True)
        disk = device.storage_gb()
        if disk:
            e.add_field(name="저장공간", value=f"{disk[1]:.1f} GB 남음", inline=True)

        llm = self.bot.get_cog("LLM")
        if llm:
            e.add_field(name="LLM 서버", value=await llm.health_text(), inline=True)

        up = f"봇 {device.fmt_duration(time.time() - self.started)}"
        sys_up = device.system_uptime()
        if sys_up:
            up += f" · 폰 {device.fmt_duration(sys_up)}"
        e.set_footer(text=f"가동 시간: {up}")
        await interaction.followup.send(embed=e)


async def setup(bot: commands.Bot):
    await bot.add_cog(Status(bot))
