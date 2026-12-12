"""Focus sprint timer handlers (without per-second edits to avoid FloodWait)."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.callbacks import FocusCb
from app.bot.keyboards.inline import (
    focus_active_kb,
    focus_duration_kb,
    focus_link_choice_kb,
    focus_pick_task_kb,
    fsm_cancel_kb,
)
from app.bot.keyboards.reply import BTN_FOCUS, MAIN_MENU_BUTTONS
from app.bot.states import FocusStates
from app.db.models import FocusSession, FocusSessionStatus, User
from app.db.repositories.focus import FocusRepository
from app.db.repositories.tasks import TaskRepository
from app.scheduler.jobs import cancel_focus_job, schedule_focus_job
from app.services.formatting import esc, fmt_minutes, parse_int_in_range, truncate
from app.services.telegram import safe_edit_text
from app.services.timezone import format_local_time

router = Router(name="focus")


def render_active_focus_text(focus_session: FocusSession, user: User) -> str:
    start_str = format_local_time(focus_session.started_at, user.timezone)
    end_str = format_local_time(focus_session.ends_at, user.timezone)
    lines = [
        "⏱ <b>Фокус-спринт запущен</b>",
        "",
        "<blockquote>"
        f"Длительность: <b>{fmt_minutes(focus_session.duration_minutes)}</b>\n"
        f"Время: <b>{start_str} → {end_str}</b> ({esc(user.timezone)})"
        "</blockquote>",
    ]
    if focus_session.linked_task:
        lines.append(f"\n📋 Задача: <i>{esc(truncate(focus_session.linked_task.text, 200))}</i>")

    lines.append("\nНапишу, когда время выйдет.")
    return "\n".join(lines)


async def _start_focus_sprint(
    *,
    session: AsyncSession,
    user: User,
    bot: Bot,
    scheduler: AsyncIOScheduler,
    duration_minutes: int,
    linked_task_id: int | None = None,
) -> tuple[FocusSession, bool]:
    """Create and schedule a focus session unless user already has an active one."""
    focus_repo = FocusRepository(session)
    existing = await focus_repo.get_active_for_user(user.id)
    if existing is not None:
        return existing, False

    focus_session = await focus_repo.create(
        user_id=user.id,
        duration_minutes=duration_minutes,
        linked_task_id=linked_task_id,
    )
    schedule_focus_job(scheduler, bot, focus_session)
    return focus_session, True


@router.message(F.text == BTN_FOCUS)
async def show_focus_button(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    active = await FocusRepository(session).get_active_for_user(user.id)
    if active is not None:
        await message.answer(
            render_active_focus_text(active, user),
            reply_markup=focus_active_kb(active.id),
        )
        return

    await message.answer(
        "⏱ <b>Режим фокуса</b>\n\n"
        "<blockquote>Выбери длительность спринта или напиши <code>/focus 25</code>.</blockquote>",
        reply_markup=focus_duration_kb(),
    )


@router.message(Command("focus"))
async def show_focus_menu(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
    scheduler: AsyncIOScheduler | None = None,
) -> None:
    await state.clear()
    active = await FocusRepository(session).get_active_for_user(user.id)
    if active is not None:
        await message.answer(
            render_active_focus_text(active, user),
            reply_markup=focus_active_kb(active.id),
        )
        return

    raw_arg = (command.args or "").strip()
    if raw_arg:
        duration = parse_int_in_range(raw_arg, 1, 240)
        if duration is None:
            await message.answer(
                "Укажи длительность в минутах от 1 до 240, например: <code>/focus 25</code>."
            )
            return
        if scheduler is not None:
            focus_session, _ = await _start_focus_sprint(
                session=session,
                user=user,
                bot=bot,
                scheduler=scheduler,
                duration_minutes=duration,
            )
            await message.answer(
                render_active_focus_text(focus_session, user),
                reply_markup=focus_active_kb(focus_session.id),
            )
            return

    await message.answer(
        "⏱ <b>Режим фокуса</b>\n\n"
        "<blockquote>Выбери длительность спринта или напиши <code>/focus 25</code>.</blockquote>",
        reply_markup=focus_duration_kb(),
    )


@router.callback_query(FocusCb.filter(F.action == "back"))
async def cb_focus_back(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    if callback.message:
        await safe_edit_text(
            callback.message,
            "⏱ <b>Режим фокуса</b>\n\n"
            "<blockquote>Выбери длительность спринта или напиши <code>/focus 25</code>.</blockquote>",
            reply_markup=focus_duration_kb(),
        )


@router.callback_query(FocusCb.filter(F.action == "pick_dur"))
async def cb_focus_pick_duration(
    callback: CallbackQuery,
    callback_data: FocusCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await callback.answer()
    duration = callback_data.value
    await state.update_data(focus_duration=duration)

    tasks = await TaskRepository(session).list_for_user(user.id, only_open=True, limit=1)
    if callback.message:
        prompt = (
            "Привязать задачу, чтобы отметить её в 1 тап после финиша?"
            if tasks
            else "Открытых задач пока нет — можно сразу запускать таймер."
        )
        await safe_edit_text(
            callback.message,
            f"⏱ <b>Спринт на {fmt_minutes(duration)}</b>\n\n<blockquote>{prompt}</blockquote>",
            reply_markup=focus_link_choice_kb(duration, has_tasks=bool(tasks)),
        )


@router.callback_query(FocusCb.filter(F.action == "custom_dur"))
async def cb_focus_custom_duration(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.set_state(FocusStates.waiting_for_custom_minutes)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "⏱ <b>Своё время</b>\n\nВведи длительность спринта в минутах (от 1 до 240):",
            reply_markup=fsm_cancel_kb(
                back_callback=FocusCb(action="back").pack(),
                back_label="⬅️ Назад",
            ),
        )


@router.message(
    FocusStates.waiting_for_custom_minutes,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_focus_custom_minutes(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    duration = parse_int_in_range(message.text, 1, 240)
    if duration is None:
        await message.answer("Нужно целое число от 1 до 240 минут. Попробуй ещё раз:")
        return

    await state.clear()
    await state.update_data(focus_duration=duration)

    tasks = await TaskRepository(session).list_for_user(user.id, only_open=True, limit=1)
    prompt = (
        "Привязать задачу, чтобы отметить её в 1 тап после финиша?"
        if tasks
        else "Открытых задач пока нет — можно сразу запускать таймер."
    )
    await message.answer(
        f"⏱ <b>Спринт на {fmt_minutes(duration)}</b>\n\n<blockquote>{prompt}</blockquote>",
        reply_markup=focus_link_choice_kb(duration, has_tasks=bool(tasks)),
    )


@router.callback_query(FocusCb.filter(F.action == "link_none"))
async def cb_focus_start_unlinked(
    callback: CallbackQuery,
    callback_data: FocusCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
    scheduler: AsyncIOScheduler,
) -> None:
    await state.clear()
    focus_session, started_now = await _start_focus_sprint(
        session=session,
        user=user,
        bot=bot,
        scheduler=scheduler,
        duration_minutes=callback_data.value,
    )
    await callback.answer("Спринт пошёл!" if started_now else "Спринт уже активен")
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_active_focus_text(focus_session, user),
            reply_markup=focus_active_kb(focus_session.id),
        )


@router.callback_query(FocusCb.filter(F.action == "link_task_list"))
async def cb_focus_pick_task_list(
    callback: CallbackQuery,
    callback_data: FocusCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.update_data(focus_duration=callback_data.value)
    tasks = await TaskRepository(session).list_for_user(user.id, only_open=True, limit=10)
    if not tasks:
        if callback.message:
            await safe_edit_text(
                callback.message,
                "Открытых задач нет — можно запустить спринт без привязки.",
                reply_markup=focus_duration_kb(),
            )
        return
    if callback.message:
        await safe_edit_text(
            callback.message,
            f"📋 <b>Выбери задачу на {fmt_minutes(callback_data.value)}:</b>",
            reply_markup=focus_pick_task_kb(tasks, callback_data.value),
        )


@router.callback_query(FocusCb.filter(F.action == "start_task"))
async def cb_focus_start_with_task(
    callback: CallbackQuery,
    callback_data: FocusCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
    scheduler: AsyncIOScheduler,
) -> None:
    data = await state.get_data()
    duration = callback_data.extra or int(data.get("focus_duration", 25))
    await state.clear()

    task = await TaskRepository(session).get_by_id(callback_data.value, user.id)
    linked_task_id = task.id if task else None

    focus_session, started_now = await _start_focus_sprint(
        session=session,
        user=user,
        bot=bot,
        scheduler=scheduler,
        duration_minutes=duration,
        linked_task_id=linked_task_id,
    )
    await callback.answer("Спринт запущен!" if started_now else "Спринт уже активен")
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_active_focus_text(focus_session, user),
            reply_markup=focus_active_kb(focus_session.id),
        )


@router.callback_query(FocusCb.filter(F.action == "cancel"))
async def cb_focus_cancel(
    callback: CallbackQuery,
    callback_data: FocusCb,
    session: AsyncSession,
    user: User,
    scheduler: AsyncIOScheduler,
) -> None:
    repo = FocusRepository(session)
    existing = await repo.get_by_id(callback_data.value)
    if existing is None or existing.user_id != user.id:
        await callback.answer("Спринт не найден.")
        return

    _, changed = await repo.set_status(
        existing.id, FocusSessionStatus.CANCELLED, only_if_active=True
    )
    cancel_focus_job(scheduler, existing.id)

    if changed:
        await callback.answer("Спринт отменён")
        if callback.message:
            await safe_edit_text(
                callback.message,
                "🛑 <b>Спринт отменён</b>\n\n"
                "<blockquote>Когда будешь готов — выбери новую длительность:</blockquote>",
                reply_markup=focus_duration_kb(),
            )
    else:
        await callback.answer("Этот спринт уже завершён или отменён.")


@router.callback_query(FocusCb.filter(F.action == "complete_task"))
async def cb_focus_complete_linked_task(
    callback: CallbackQuery,
    callback_data: FocusCb,
    session: AsyncSession,
    user: User,
) -> None:
    task, changed = await TaskRepository(session).mark_done(callback_data.value, user.id)
    if task is None:
        await callback.answer("Задача не найдена или удалена.", show_alert=True)
        return
    if changed:
        await callback.answer("Задача засчитана! ✅")
    else:
        await callback.answer("Задача уже выполнена ✅")

    if callback.message:
        await safe_edit_text(
            callback.message,
            f"⏱ <b>Фокус завершён</b>\n\n"
            f"✅ Выполнено: <b>{esc(truncate(task.text, 200))}</b>",
        )
