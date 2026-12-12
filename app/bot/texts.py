"""Short, reusable user-facing copy for CipherBot."""

from __future__ import annotations

HELP_TEXT = (
    "❓ <b>Как пользоваться CipherBot</b>\n\n"
    "<blockquote>"
    "1. <b>Задачи</b> — добавь дело кнопкой «➕ Задача» или командой "
    "<code>/add купить кофе</code>.\n"
    "2. <b>Фокус</b> — выбери 25 или 50 минут и работай без отвлечений.\n"
    "3. <b>Инбокс</b> — кидай мысли, а потом превращай их в задачи.\n"
    "4. <b>Челленджи</b> — создай дуэль или командный котёл и позови друзей.\n"
    "5. <b>Настройки</b> — часовой пояс, дайджест и итоги недели."
    "</blockquote>\n\n"
    "Быстрые команды: <code>/add</code> · <code>/focus</code> · "
    "<code>/inbox</code> · <code>/challenges</code> · <code>/settings</code>"
)


def welcome_text(display_name: str) -> str:
    return (
        f"👋 <b>Привет, {display_name}!</b>\n"
        "Я <b>CipherBot</b> — твой личный трекер задач, фокуса и челленджей.\n\n"
        "<blockquote>📋 Задачи · ⏱ Фокус · 📥 Инбокс · 🏆 Челленджи</blockquote>\n"
        "Начни с <code>/add купить кофе</code> или выбери раздел в меню ниже."
    )


TIMEZONE_ONBOARDING_TEXT = (
    "🌍 <b>Один шаг — и всё по твоему времени.</b>\n\n"
    "<blockquote>Выбери город или оставь UTC. Это влияет на дайджест "
    "и итоги недели.</blockquote>"
)
