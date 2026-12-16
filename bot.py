import logging
import os

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
log = logging.getLogger("flipbot")

EXTENSIONS = ["cogs.status", "cogs.llm"]


class FlipBot(commands.Bot):
    def __init__(self):
        # 슬래시 명령어만 쓰므로 특권 인텐트(메시지 내용 등)는 필요 없다
        super().__init__(command_prefix="!", intents=discord.Intents.default())

    async def setup_hook(self):
        for ext in EXTENSIONS:
            if ext == "cogs.llm" and os.getenv("LLM_ENABLED", "1") != "1":
                continue
            await self.load_extension(ext)
            log.info("loaded %s", ext)

        guild_id = os.getenv("GUILD_ID")
        if guild_id:
            # 특정 서버에만 등록하면 명령어가 바로 뜬다
            guild = discord.Object(id=int(guild_id))
            self.tree.copy_global_to(guild=guild)
            synced = await self.tree.sync(guild=guild)
        else:
            synced = await self.tree.sync()
        log.info("synced %d slash commands", len(synced))

    async def on_ready(self):
        log.info("logged in as %s (%s)", self.user, self.user.id)
        await self.change_presence(activity=discord.Game("플립3에서 24시간 근무 중"))


if __name__ == "__main__":
    FlipBot().run(os.environ["DISCORD_TOKEN"], log_handler=None)
