import asyncio
import logging
import os
import re
from pathlib import Path

import asyncpg
from aiohttp import web
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.fsm.storage.memory import SimpleEventIsolation

from .bot import GUEST_COMMANDS, router
from .config import Config
from .db import Repository
from .web import build_web

LOG = logging.getLogger("krug")
TOKEN_SHAPE = re.compile(r"[0-9]{5,}:[A-Za-z0-9_-]{20,}")


class SafeFormatter(logging.Formatter):
    def format(self, record):
        return TOKEN_SHAPE.sub("[BOT_TOKEN]", super().format(record))


async def main(config, session=None):
    pool = await asyncpg.create_pool(config.database, min_size=1, max_size=10, command_timeout=15)
    runner = None
    try:
        repo = Repository(pool, config.admin_ids)
        await repo.initialize()
        runner = web.AppRunner(build_web(repo, config), access_log=None)
        await runner.setup()
        host = os.environ.get("BIND_HOST", "0.0.0.0")
        await web.TCPSite(runner, host, int(os.environ.get("PORT", "8080"))).start()
        async with Bot(config.token, session=session,
                       default=DefaultBotProperties(parse_mode=ParseMode.HTML)) as bot:
            dispatcher = Dispatcher(events_isolation=SimpleEventIsolation())
            dispatcher.include_router(router)
            if (await bot.get_webhook_info()).url:
                raise RuntimeError("У бота активен вебхук. Отключите старую установку перед запуском КРУГА.")
            await bot.set_my_commands(GUEST_COMMANDS)
            LOG.info("КРУГ запущен. Режим: %s", "тест" if config.demo else "пилот")
            await dispatcher.start_polling(
                bot, repo=repo, config=config, close_bot_session=False,
                handle_as_tasks=False, allowed_updates=dispatcher.resolve_used_update_types(),
            )
    finally:
        if runner is not None:
            await runner.cleanup()
        await pool.close()


if __name__ == "__main__":
    # Compose supplies the environment. The optional credential file supports systemd.
    credential_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    if credential_dir and not os.environ.get("BOT_TOKEN"):
        os.environ["BOT_TOKEN"] = (Path(credential_dir) / "bot_token").read_text().strip()
    handler = logging.StreamHandler()
    handler.setFormatter(SafeFormatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
    logging.basicConfig(level=logging.INFO, handlers=[handler])
    try:
        asyncio.run(main(Config.load()))
    except (ValueError, TelegramUnauthorizedError, RuntimeError) as error:
        LOG.error("%s", error)
        raise SystemExit(1) from None
