"""Middleware ensuring the Telegram user exists in PostgreSQL and setting log user_id."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from aiogram import BaseMiddleware
from aiogram.types import TelegramObject, User as TgUser
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.repositories.users import UserRepository
from app.logging_config import current_user_id


class UserMiddleware(BaseMiddleware):
    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user: TgUser | None = data.get("event_from_user")
        session: AsyncSession | None = data.get("session")

        token = current_user_id.set(tg_user.id if tg_user is not None else None)
        try:
            if tg_user is not None and session is not None and not tg_user.is_bot:
                settings = get_settings()
                repo = UserRepository(session)
                user, created = await repo.get_or_create(
                    user_id=tg_user.id,
                    username=tg_user.username,
                    full_name=tg_user.full_name,
                    default_timezone=settings.default_timezone,
                    default_digest_hour=settings.default_digest_hour,
                )
                data["user"] = user
                data["is_new_user"] = created

            return await handler(event, data)
        finally:
            current_user_id.reset(token)
