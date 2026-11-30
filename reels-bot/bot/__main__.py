"""Ishga tushirish: python -m bot"""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.client.telegram import TelegramAPIServer
from aiogram.enums import ParseMode

from .app import ReelsBot
from .config import Settings
from .db import Store
from .llm import ClaudePlanner
from .media import Transcriber
from .pipeline import Pipeline
from .templates import load_templates
from .tg_session import EnvProxySession, env_has_proxy

log = logging.getLogger("bot")


async def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    settings = Settings.from_env()
    templates = load_templates(settings.skills_dir, settings.enabled_templates)
    for t in templates.values():
        log.info("Shablon: /%s (%s)%s", t.command, t.name, " [VAQTINCHA skill]" if t.placeholder else "")
    settings.work_dir.mkdir(parents=True, exist_ok=True)

    transcriber = Transcriber(settings.whisper_model, settings.whisper_device, settings.whisper_compute_type,
                              settings.whisper_language)
    planner = ClaudePlanner(settings.claude_model, settings.claude_effort) if settings.use_claude else None
    if planner is None:
        log.warning("ANTHROPIC_API_KEY yo'q: montaj rejasi oddiy qoidalar bilan tuziladi")
    else:
        log.info("Claude: %s, effort=%s", settings.claude_model, settings.claude_effort)

    session_cls = EnvProxySession if env_has_proxy() else AiohttpSession
    session = session_cls()
    if settings.telegram_api_url:
        session = session_cls(api=TelegramAPIServer.from_base(settings.telegram_api_url, is_local=True))
        log.info("Local Bot API server: %s", settings.telegram_api_url)
    bot = Bot(settings.telegram_token, session=session, default=DefaultBotProperties(parse_mode=ParseMode.HTML))

    app = ReelsBot(settings, templates, Store(settings.db_path), Pipeline(settings, transcriber, planner))
    await app.set_commands(bot)
    # Whisper modelini oldindan yuklab qo'yamiz, birinchi foydalanuvchi kutib qolmasin.
    warm = asyncio.create_task(asyncio.to_thread(transcriber.warmup))
    warm.add_done_callback(lambda t: t.exception() and log.error("Whisper yuklanmadi: %s", t.exception()))
    log.info("Bot ishga tushdi")
    await app.dispatcher().start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
