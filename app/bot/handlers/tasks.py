"""Clean Tasks screen: list, quick add, toggle, delete, and clear completed."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.callbacks import TaskCb
from app.bot.keyboards.inline import PAGE_SIZE, fsm_cancel_kb, tasks_kb
from app.bot.keyboards.reply import BTN_TODAY, MAIN_MENU_BUTTONS
from app.bot.states import TaskStates
from app.db.models import User
from app.db.repositories.tasks import TaskRepository
from app.services.formatting import (
    MAX_TASK_LEN,
    clamp_html_message,
    esc,
    paginate_items,
    truncate,
)
from app.services.telegram import safe_edit_text
from app.services.timezone import today_local

router = Router(name="tasks")


async def build_tasks_view(
    session: AsyncSession,
    user: User,
    *,
    page: int = 1,
    delete_mode: bool = False,
) -> tuple[str, InlineKeyboardMarkup]:
    """Render the paginated Tasks screen and its inline keyboard."""
    task_repo = TaskRepository(session)
    all_tasks = await task_repo.list_for_user(user.id, only_open=False, limit=200)

    if delete_mode and not all_tasks:
        delete_mode = False

    shown_tasks, safe_page, total_pages = paginate_items(all_tasks, page, PAGE_SIZE)

    open_tasks_count = sum(1 for task in all_tasks if not task.is_done)
    done_tasks_count = len(all_tasks) - open_tasks_count

    local_today = today_local(user.timezone)
    page_suffix = f" · стр. {safe_page}/{total_pages}" if total_pages > 1 else ""
    lines = [
        f"📋 <b>Задачи</b> · <i>{local_today.strftime('%d.%m.%Y')}</i>{page_suffix}",
        "",
        "<blockquote>"
        f"Открыто: <b>{open_tasks_count}</b> · Выполнено: <b>{done_tasks_count}</b>"
        "</blockquote>",
    ]
    if delete_mode:
        lines.append("🗑 <i>Режим удаления: нажми на задачу, чтобы удалить её.</i>")

    lines.append("")
    if not all_tasks:
        lines.append(
            "Список задач пуст.\n"
            "Нажми «➕ Задача» или просто напиши <code>/add купить кофе</code>."
        )
    elif not shown_tasks:
        lines.append("<i>На этой странице задач нет.</i>")
    else:
        for task in shown_tasks:
            shown = esc(truncate(task.text, 180))
            if task.is_done:
                lines.append(f"✅ <s>{shown}</s>")
            else:
                lines.append(f"⬜️ {shown}")

    kb = tasks_kb(
        shown_tasks,
        delete_mode=delete_mode,
        page=safe_page,
        total_pages=total_pages,
        has_done_tasks=done_tasks_count > 0,
        has_any_items=bool(all_tasks),
    )
    return clamp_html_message("\n".join(lines)), kb


@router.message(F.text == BTN_TODAY)
@router.message(Command("tasks"))
@router.message(Command("today"))
async def show_tasks(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    text, kb = await build_tasks_view(session, user, page=1)
    await message.answer(text, reply_markup=kb)


@router.message(Command("add"))
async def cmd_add_task(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    task_text = (command.args or "").strip()
    if not task_text:
        await state.set_state(TaskStates.waiting_for_text)
        await message.answer(
            "✍️ Напиши текст задачи одной строкой:",
            reply_markup=fsm_cancel_kb(
                back_callback=TaskCb(action="view", page=1).pack(),
                back_label="⬅️ К задачам",
            ),
        )
        return

    if len(task_text) > MAX_TASK_LEN:
        await message.answer(
            f"Задача слишком длинная ({len(task_text)} симв.) — сократи до "
            f"{MAX_TASK_LEN} символов."
        )
        return

    repo = TaskRepository(session)
    task = await repo.create(user.id, task_text)
    text, kb = await build_tasks_view(session, user, page=1)
    await message.answer(f"➕ Задача добавлена: <b>{esc(truncate(task.text, 200))}</b>")
    await message.answer(text, reply_markup=kb)


@router.callback_query(TaskCb.filter(F.action == "view"))
async def cb_tasks_view(
    callback: CallbackQuery,
    callback_data: TaskCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    if callback.message is None:
        return
    text, kb = await build_tasks_view(session, user, page=callback_data.page)
    await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(TaskCb.filter(F.action == "add"))
async def cb_task_add_prompt(
    callback: CallbackQuery,
    callback_data: TaskCb,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.set_state(TaskStates.waiting_for_text)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "✍️ <b>Новая задача</b>\n\n"
            "Напиши текст одним сообщением (до 500 символов):",
            reply_markup=fsm_cancel_kb(
                back_callback=TaskCb(action="view", page=callback_data.page).pack(),
                back_label="⬅️ Назад",
            ),
        )


@router.message(
    TaskStates.waiting_for_text,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_task_create(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    raw = (message.text or "").strip()
    if not raw:
        await message.answer("Пустой текст не подходит. Напиши текст задачи:")
        return
    if len(raw) > MAX_TASK_LEN:
        await message.answer(
            f"Слишком длинно ({len(raw)} симв.) — сократи до {MAX_TASK_LEN} символов:"
        )
        return

    await state.clear()
    repo = TaskRepository(session)
    task = await repo.create(user.id, raw)
    text, kb = await build_tasks_view(session, user, page=1)
    await message.answer(f"➕ Задача добавлена: <b>{esc(truncate(task.text, 200))}</b>")
    await message.answer(text, reply_markup=kb)


@router.callback_query(TaskCb.filter(F.action == "toggle"))
async def cb_task_toggle(
    callback: CallbackQuery,
    callback_data: TaskCb,
    session: AsyncSession,
    user: User,
) -> None:
    repo = TaskRepository(session)
    task = await repo.toggle_done(callback_data.id, user.id)
    if task is None:
        await callback.answer("Задача уже удалена.")
    elif task.is_done:
        await callback.answer("Готово! ✅")
    else:
        await callback.answer("Вернул в работу ⬜️")

    if callback.message:
        text, kb = await build_tasks_view(
            session, user, page=callback_data.page
        )
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(TaskCb.filter(F.action == "manage_del"))
async def cb_task_manage_delete(
    callback: CallbackQuery,
    callback_data: TaskCb,
    session: AsyncSession,
    user: User,
) -> None:
    await callback.answer("Выбери задачу для удаления")
    if callback.message:
        text, kb = await build_tasks_view(
            session,
            user,
            page=callback_data.page,
            delete_mode=True,
        )
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(TaskCb.filter(F.action == "delete"))
async def cb_task_delete(
    callback: CallbackQuery,
    callback_data: TaskCb,
    session: AsyncSession,
    user: User,
) -> None:
    repo = TaskRepository(session)
    deleted = await repo.delete(callback_data.id, user.id)
    await callback.answer("Задача удалена 🗑" if deleted else "Уже удалена")

    if callback.message:
        text, kb = await build_tasks_view(
            session,
            user,
            page=callback_data.page,
            delete_mode=True,
        )
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(TaskCb.filter(F.action == "clear_done"))
async def cb_task_clear_done(
    callback: CallbackQuery,
    callback_data: TaskCb,
    session: AsyncSession,
    user: User,
) -> None:
    repo = TaskRepository(session)
    removed = await repo.clear_completed(user.id)
    if removed:
        await callback.answer(f"Очистил выполненные ({removed}) 🧹")
    else:
        await callback.answer("Выполненных задач нет.")

    if callback.message:
        text, kb = await build_tasks_view(
            session, user, page=callback_data.page
        )
        await safe_edit_text(callback.message, text, reply_markup=kb)
