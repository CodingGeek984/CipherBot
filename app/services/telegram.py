"""Safe Telegram API helpers guarding against Forbidden, BadRequest, and RetryAfter."""

from __future__ import annotations

import asyncio
import logging

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import InlineKeyboardMarkup, Message

from app.services.formatting import clamp_html_message

logger = logging.getLogger(__name__)

_MAX_RETRY_WAIT_SECONDS = 5.0
_BOT_USERNAME_CACHE: dict[int, str | None] = {}


def cache_bot_username(bot_id: int, username: str | None) -> None:
    _BOT_USERNAME_CACHE[bot_id] = username


async def get_bot_username(bot: Bot) -> str | None:
    """Return cached bot username, fetching get_me() at most once per bot_id."""
    if bot.id in _BOT_USERNAME_CACHE:
        return _BOT_USERNAME_CACHE[bot.id]
    me = await bot.get_me()
    _BOT_USERNAME_CACHE[bot.id] = me.username
    return me.username


async def safe_send_message(
    bot: Bot,
    chat_id: int,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> bool:
    """Send a message safely, handling Forbidden, BadRequest, RetryAfter, and 4096-char limit."""
    safe_text = clamp_html_message(text)
    for attempt in range(2):
        try:
            await bot.send_message(
                chat_id=chat_id, text=safe_text, reply_markup=reply_markup
            )
            return True
        except TelegramRetryAfter as exc:
            wait_sec = min(float(exc.retry_after), _MAX_RETRY_WAIT_SECONDS)
            logger.warning(
                "TelegramRetryAfter (%ss) sending to user %s (attempt %s).",
                exc.retry_after,
                chat_id,
                attempt + 1,
            )
            if attempt == 0:
                await asyncio.sleep(wait_sec)
                continue
            return False
        except TelegramForbiddenError:
            logger.warning("Cannot send message to user %s: bot was blocked.", chat_id)
            return False
        except TelegramBadRequest as exc:
            logger.warning("TelegramBadRequest sending to user %s: %s", chat_id, exc)
            return False
        except Exception:
            logger.exception("Unexpected error sending message to user %s", chat_id)
            return False
    return False


async def safe_edit_text(
    message: Message,
    text: str,
    *,
    reply_markup: InlineKeyboardMarkup | None = None,
) -> None:
    """Edit message text safely, ignoring 'message is not modified' and handling RetryAfter."""
    safe_text = clamp_html_message(text)
    try:
        await message.edit_text(text=safe_text, reply_markup=reply_markup)
    except TelegramRetryAfter as exc:
        logger.warning(
            "TelegramRetryAfter (%ss) editing message %s.",
            exc.retry_after,
            message.message_id,
        )
        await asyncio.sleep(min(float(exc.retry_after), _MAX_RETRY_WAIT_SECONDS))
        try:
            await message.edit_text(text=safe_text, reply_markup=reply_markup)
        except (TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter) as retry_exc:
            logger.warning("Retry edit failed for message %s: %s", message.message_id, retry_exc)
    except TelegramBadRequest as exc:
        if "message is not modified" in str(exc).lower():
            return
        logger.warning("Failed to edit message %s: %s", message.message_id, exc)
        try:
            await message.answer(text=safe_text, reply_markup=reply_markup)
        except (TelegramForbiddenError, TelegramBadRequest, TelegramRetryAfter) as fallback_exc:
            logger.warning(
                "Fallback answer failed in chat %s: %s", message.chat.id, fallback_exc
            )
    except TelegramForbiddenError:
        logger.warning("Forbidden editing message in chat %s", message.chat.id)
