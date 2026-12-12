"""Main minimalist ReplyKeyboard menu."""

from __future__ import annotations

from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

BTN_TODAY = "📋 Задачи"
BTN_FOCUS = "⏱ Фокус"
BTN_INBOX = "📥 Инбокс"
BTN_CHALLENGES = "🏆 Челленджи"
BTN_SETTINGS = "⚙️ Настройки"

MAIN_MENU_BUTTONS: frozenset[str] = frozenset(
    {BTN_TODAY, BTN_FOCUS, BTN_INBOX, BTN_CHALLENGES, BTN_SETTINGS}
)


def main_menu_kb() -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text=BTN_TODAY), KeyboardButton(text=BTN_FOCUS)],
            [KeyboardButton(text=BTN_INBOX), KeyboardButton(text=BTN_CHALLENGES)],
            [KeyboardButton(text=BTN_SETTINGS)],
        ],
        resize_keyboard=True,
        input_field_placeholder="Выбери раздел или напиши задачу",
    )
