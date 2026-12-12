"""CipherBot entrypoint: DB healthcheck, IPv4 Telegram session, scheduler & timer recovery."""

from __future__ import annotations

import asyncio
import logging
import socket

from aiohttp import ClientSession, ThreadedResolver
from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.bot.handlers import register_handlers
from app.bot.middlewares import (
    DbSessionMiddleware,
    ThrottlingMiddleware,
    UserMiddleware,
)
from app.config import get_settings
from app.db.base import async_engine, async_session_maker, check_db_connection
from app.db.seeder import ensure_system_templates
from app.logging_config import configure_logging
from app.scheduler.jobs import restore_active_focus_sessions, setup_scheduler
from app.services.telegram import cache_bot_username


class IPv4AiohttpSession(AiohttpSession):
    """Force IPv4, system DNS resolver, and env proxy support for api.telegram.org."""

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self._connector_init["family"] = socket.AF_INET
        self._connector_init["resolver"] = ThreadedResolver()

    async def create_session(self) -> ClientSession:
        if self._should_reset_connector:
            await self.close()

        if self._session is None or self._session.closed:
            self._session = ClientSession(
                connector=self._connector_type(**self._connector_init),
                trust_env=True,
            )
            self._should_reset_connector = False

        return self._session


async def set_bot_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start", description="Запуск и главное меню"),
        BotCommand(command="tasks", description="Список задач"),
        BotCommand(command="add", description="Быстро добавить задачу: /add <текст>"),
        BotCommand(command="focus", description="Фокус-спринт: /focus или /focus <мин>"),
        BotCommand(command="inbox", description="Инбокс: /inbox или /inbox <мысль>"),
        BotCommand(command="challenges", description="Челленджи с друзьями"),
        BotCommand(command="settings", description="Настройки и шпаргалка"),
        BotCommand(command="cancel", description="Отменить текущий ввод"),
        BotCommand(command="help", description="Как пользоваться ботом"),
    ]
    await bot.set_my_commands(commands)


async def main() -> None:
    settings = get_settings()
    configure_logging(
        settings.log_level,
        bot_token=settings.bot_token,
        database_url=settings.database_url,
    )
    logger = logging.getLogger(__name__)

    bot: Bot | None = None
    scheduler: AsyncIOScheduler | None = None

    try:
        # Verify PostgreSQL connection via SELECT 1 (do NOT call create_all/drop_all)
        await check_db_connection()

        # Seed system templates only if missing
        async with async_session_maker() as session:
            await ensure_system_templates(session)

        telegram_session = IPv4AiohttpSession()
        bot = Bot(
            token=settings.bot_token,
            session=telegram_session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
        dp = Dispatcher(storage=MemoryStorage())

        # Outer middlewares: anti-flood throttling -> DB session -> User & log context
        dp.update.outer_middleware(ThrottlingMiddleware())
        dp.update.outer_middleware(DbSessionMiddleware(async_session_maker))
        dp.update.outer_middleware(UserMiddleware())

        register_handlers(dp)

        scheduler = setup_scheduler(bot)
        dp["scheduler"] = scheduler

        scheduler.start()
        await restore_active_focus_sessions(scheduler, bot)

        # Authenticate before polling and cache bot_username to avoid repeated getMe calls
        me = await bot.get_me()
        cache_bot_username(me.id, me.username)
        logger.info(
            "Telegram authorization OK: @%s (id=%s).",
            me.username or "unknown",
            me.id,
        )
        await set_bot_commands(bot)

        logger.info("Starting CipherBot polling...")
        await dp.start_polling(
            bot,
            allowed_updates=dp.resolve_used_update_types(),
        )
    finally:
        logger.info("Shutting down CipherBot...")
        if scheduler is not None and scheduler.running:
            scheduler.shutdown(wait=False)
        if bot is not None:
            await bot.session.close()
        await async_engine.dispose()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.getLogger(__name__).info("CipherBot stopped.")