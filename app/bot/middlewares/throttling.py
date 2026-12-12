"""Lightweight in-memory anti-flood throttling middleware."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
import logging
import time
from typing import Any

from aiogram import BaseMiddleware
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import CallbackQuery, Message, TelegramObject, Update, User as TgUser

from app.bot.keyboards.reply import MAIN_MENU_BUTTONS

logger = logging.getLogger(__name__)


class ThrottlingMiddleware(BaseMiddleware):
    """Per-user rate limiter protecting handlers from rapid spam without dropping menu navigation."""

    def __init__(
        self,
        *,
        message_interval: float = 0.25,
        callback_interval: float = 0.2,
        max_tracked_users: int = 10_000,
    ) -> None:
        self.message_interval = message_interval
        self.callback_interval = callback_interval
        self.max_tracked_users = max_tracked_users
        self._last_seen: dict[tuple[int, str], float] = {}

    def _cleanup_if_needed(self, now: float) -> None:
        if len(self._last_seen) < self.max_tracked_users:
            return
        cutoff = now - max(self.message_interval, self.callback_interval, 60.0)
        self._last_seen = {
            key: ts for key, ts in self._last_seen.items() if ts >= cutoff
        }

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        tg_user: TgUser | None = data.get("event_from_user")
        if tg_user is None or tg_user.is_bot:
            return await handler(event, data)

        inner_cb: CallbackQuery | None = None
        inner_msg: Message | None = None
        if isinstance(event, Update):
            if event.callback_query is not None:
                kind = "cb"
                interval = self.callback_interval
                inner_cb = event.callback_query
            elif event.message is not None:
                kind = "msg"
                interval = self.message_interval
                inner_msg = event.message
            else:
                return await handler(event, data)
        elif isinstance(event, CallbackQuery):
            kind = "cb"
            interval = self.callback_interval
            inner_cb = event
        elif isinstance(event, Message):
            kind = "msg"
            interval = self.message_interval
            inner_msg = event
        else:
            return await handler(event, data)

        # Never silently drop commands or main Reply menu taps
        if inner_msg is not None and inner_msg.text:
            txt = inner_msg.text.strip()
            if txt.startswith("/") or txt in MAIN_MENU_BUTTONS:
                return await handler(event, data)

        now = time.monotonic()
        self._cleanup_if_needed(now)

        key = (tg_user.id, kind)
        last = self._last_seen.get(key)
        if last is not None and (now - last) < interval:
            logger.debug("Throttled %s event from user %s", kind, tg_user.id)
            if inner_cb is not None:
                try:
                    await inner_cb.answer("Чуть помедленнее ⏳", show_alert=False)
                except (TelegramBadRequest, TelegramForbiddenError):
                    logger.debug(
                        "Could not answer throttled callback for user %s", tg_user.id
                    )
            return None

        self._last_seen[key] = now
        return await handler(event, data)
