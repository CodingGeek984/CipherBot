"""Fallback handler so unhandled text or commands never leave the bot silent."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.types import Message

from app.bot.keyboards.reply import main_menu_kb

router = Router(name="fallback")


@router.message(F.text)
async def handle_unmatched_text(message: Message) -> None:
    text = (message.text or "").strip()
    if text.startswith("/"):
        await message.answer(
            "Неизвестная команда. Нажми <b>/help</b> или выбери раздел в меню ниже.",
            reply_markup=main_menu_kb(),
        )
        return

    await message.answer(
        "Не совсем понял сообщение.\n\n"
        "<blockquote>"
        "• Добавить задачу: <code>/add текст</code>\n"
        "• Записать мысль: <code>/inbox текст</code>\n"
        "• Или выбери нужный раздел в меню внизу."
        "</blockquote>",
        reply_markup=main_menu_kb(),
    )
