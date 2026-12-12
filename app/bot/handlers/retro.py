"""Weekly retrospective and reflection answer handlers."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.callbacks import RetroCb
from app.bot.keyboards.inline import fsm_cancel_kb, retro_kb
from app.bot.keyboards.reply import MAIN_MENU_BUTTONS
from app.bot.states import RetroStates
from app.db.models import User
from app.db.repositories.retrospectives import RetrospectiveRepository
from app.services.formatting import MAX_REFLECTION_LEN, clamp_html_message, esc, truncate
from app.services.retro import (
    REFLECTION_QUESTION,
    compute_weekly_stats,
    generate_retrospective,
    render_retrospective_text,
)
from app.services.telegram import safe_edit_text

router = Router(name="retro")


@router.message(Command("retro"))
async def cmd_retro(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    retro, stats, _ = await generate_retrospective(session, user)
    await message.answer(
        render_retrospective_text(retro, stats),
        reply_markup=retro_kb(retro.id, has_answer=bool(retro.reflection_answer)),
    )


@router.callback_query(RetroCb.filter(F.action == "open"))
async def cb_retro_open(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    retro, stats, _ = await generate_retrospective(session, user)
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_retrospective_text(retro, stats),
            reply_markup=retro_kb(retro.id, has_answer=bool(retro.reflection_answer)),
        )


@router.callback_query(RetroCb.filter(F.action == "answer"))
async def cb_retro_answer_prompt(
    callback: CallbackQuery,
    callback_data: RetroCb,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.set_state(RetroStates.waiting_for_reflection)
    await state.update_data(retro_id=callback_data.id)
    if callback.message:
        await safe_edit_text(
            callback.message,
            f"✍️ <i>{REFLECTION_QUESTION}</i>\n\n"
            "Напиши короткий ответ одним сообщением — я сохраню его в твою ретроспективу:",
            reply_markup=fsm_cancel_kb(
                back_callback=RetroCb(action="open").pack(),
                back_label="⬅️ К ретроспективе",
            ),
        )


@router.message(
    RetroStates.waiting_for_reflection,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_retro_save_answer(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    data = await state.get_data()
    retro_id = data.get("retro_id")

    answer = (message.text or "").strip()
    if not answer:
        await message.answer("Пустой ответ не сохраняю — напиши пару строк:")
        return
    if len(answer) > MAX_REFLECTION_LEN:
        await message.answer(
            f"Ответ слишком длинный ({len(answer)} симв.) — сократи до {MAX_REFLECTION_LEN} символов:"
        )
        return

    await state.clear()

    repo = RetrospectiveRepository(session)
    retro = None
    if isinstance(retro_id, int):
        retro = await repo.save_reflection(retro_id, user.id, answer)
    if retro is None:
        retro, _, _ = await generate_retrospective(session, user)
        retro = await repo.save_reflection(retro.id, user.id, answer)

    assert retro is not None
    stats = await compute_weekly_stats(session, user)
    await message.answer("✅ Ответ сохранён!")
    await message.answer(
        render_retrospective_text(retro, stats),
        reply_markup=retro_kb(retro.id, has_answer=True),
    )


@router.callback_query(RetroCb.filter(F.action == "history"))
async def cb_retro_history(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
) -> None:
    await callback.answer()
    items = await RetrospectiveRepository(session).list_recent(user.id, limit=5)
    lines = ["📜 <b>Последние недели</b>", ""]
    if not items:
        lines.append("<i>История пока пуста.</i>")
    else:
        for item in items:
            wk = item.week_start.strftime("%d.%m.%Y")
            lines.append(
                f"• Неделя с <b>{wk}</b> — закрыто задач: <b>{item.tasks_closed}</b>"
            )
            if item.reflection_answer:
                lines.append(
                    f"<blockquote>{esc(truncate(item.reflection_answer, 240))}</blockquote>"
                )
    if callback.message:
        await callback.message.answer(clamp_html_message("\n".join(lines)))
