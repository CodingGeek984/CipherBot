"""Router registration for all CipherBot handlers."""

from __future__ import annotations

from aiogram import Dispatcher

from app.bot.handlers import (
    challenges,
    errors,
    fallback,
    focus,
    inbox,
    retro,
    settings,
    start,
    tasks,
    templates,
)


def register_handlers(dp: Dispatcher) -> None:
    """Attach all domain routers and global error router to the Dispatcher."""
    dp.include_routers(
        errors.router,
        start.router,
        tasks.router,
        inbox.router,
        focus.router,
        challenges.router,
        templates.router,
        retro.router,
        settings.router,
        fallback.router,
    )
