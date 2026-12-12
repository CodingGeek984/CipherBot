"""Global error handler for unexpected exceptions across all routers."""

from __future__ import annotations

import logging

from aiogram import Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import ErrorEvent

from app.services.telegram import safe_send_message

logger = logging.getLogger(__name__)

router = Router(name="errors")

FRIENDLY_ERROR_TEXT = (
    "⚠️ Что-то пошло не так. Я уже записал ошибку — попробуй повторить действие через пару секунд."
)


@router.errors()
async def global_error_handler(event: ErrorEvent) -> bool:
    """Log full traceback and inform user politely without crashing polling."""
    update = event.update
    user_id: int | None = None
    chat_id: int | None = None

    if update.callback_query is not None:
        user_id = update.callback_query.from_user.id
        if update.callback_query.message is not None:
            chat_id = update.callback_query.message.chat.id
    elif update.message is not None:
        if update.message.from_user is not None:
            user_id = update.message.from_user.id
        chat_id = update.message.chat.id

    logger.error(
        "Unhandled exception in update %s (user=%s): %s",
        update.update_id,
        user_id,
        event.exception,
        exc_info=event.exception,
    )

    if update.callback_query is not None:
        try:
            await update.callback_query.answer(
                "Что-то пошло не так, попробуй ещё раз ⚠️", show_alert=True
            )
            return True
        except (TelegramBadRequest, TelegramForbiddenError):
            logger.debug("Could not answer error callback for user %s", user_id)

    bot = update.bot
    if bot is not None and chat_id is not None:
        await safe_send_message(bot, chat_id, FRIENDLY_ERROR_TEXT)
    return True
