"""Inbox quick notes handlers with pagination and one-line /inbox <thought> power command."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command, CommandObject
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.callbacks import InboxCb
from app.bot.keyboards.inline import PAGE_SIZE, fsm_cancel_kb, inbox_kb
from app.bot.keyboards.reply import BTN_INBOX, MAIN_MENU_BUTTONS
from app.bot.states import InboxStates
from app.db.models import User
from app.db.repositories.inbox import InboxRepository
from app.services.formatting import (
    MAX_INBOX_LEN,
    clamp_html_message,
    esc,
    paginate_items,
    truncate,
)
from app.services.telegram import safe_edit_text

router = Router(name="inbox")


async def build_inbox_view(
    session: AsyncSession, user: User, *, page: int = 1
) -> tuple[str, InlineKeyboardMarkup]:
    repo = InboxRepository(session)
    all_items = await repo.list_for_user(user.id, limit=200)
    page_items, safe_page, total_pages = paginate_items(all_items, page, PAGE_SIZE)
    start_idx = (safe_page - 1) * PAGE_SIZE + 1

    page_suffix = f" · стр. {safe_page}/{total_pages}" if total_pages > 1 else ""
    lines = [
        f"📥 <b>Инбокс</b> · <i>{len(all_items)}</i>{page_suffix}",
        "",
        "<blockquote>Быстрые мысли и ссылки. Преврати заметку в задачу одним нажатием.</blockquote>",
        "",
    ]
    if not all_items:
        lines.append(
            "Пока пусто — и это отличный порядок.\n"
            "Кинь первую мысль кнопкой «➕ Заметка» или командой "
            "<code>/inbox идея</code>."
        )
    else:
        for offset, item in enumerate(page_items):
            idx = start_idx + offset
            lines.append(f"{idx}. {esc(truncate(item.text, 220))}")

    kb = inbox_kb(
        page_items,
        page=safe_page,
        total_pages=total_pages,
        start_index=start_idx,
    )
    return clamp_html_message("\n".join(lines)), kb


@router.message(F.text == BTN_INBOX)
async def show_inbox_button(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    text, kb = await build_inbox_view(session, user, page=1)
    await message.answer(text, reply_markup=kb)


@router.message(Command("inbox"))
async def cmd_inbox(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    note_text = (command.args or "").strip()
    if note_text:
        if len(note_text) > MAX_INBOX_LEN:
            await message.answer(
                f"Заметка слишком длинная ({len(note_text)} симв.) — лимит {MAX_INBOX_LEN} символов."
            )
            return
        await InboxRepository(session).create(user.id, note_text)
        text, kb = await build_inbox_view(session, user, page=1)
        await message.answer("📥 Сохранил в инбокс!")
        await message.answer(text, reply_markup=kb)
        return

    text, kb = await build_inbox_view(session, user, page=1)
    await message.answer(text, reply_markup=kb)


@router.message(Command("note"))
async def cmd_quick_note(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    note_text = (command.args or "").strip()
    if not note_text:
        await state.set_state(InboxStates.waiting_for_text)
        await message.answer(
            "✍️ Кидай заметку, ссылку или идею:",
            reply_markup=fsm_cancel_kb(
                back_callback=InboxCb(action="page", page=1).pack(),
                back_label="⬅️ К инбоксу",
            ),
        )
        return

    if len(note_text) > MAX_INBOX_LEN:
        await message.answer(
            f"Заметка слишком длинная ({len(note_text)} симв.) — лимит {MAX_INBOX_LEN} символов."
        )
        return

    await InboxRepository(session).create(user.id, note_text)
    text, kb = await build_inbox_view(session, user, page=1)
    await message.answer("📥 Сохранил в инбокс!")
    await message.answer(text, reply_markup=kb)


@router.callback_query(InboxCb.filter(F.action == "page"))
async def cb_inbox_page(
    callback: CallbackQuery,
    callback_data: InboxCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    if callback.message:
        text, kb = await build_inbox_view(session, user, page=callback_data.page)
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(InboxCb.filter(F.action == "add"))
async def cb_inbox_add_prompt(
    callback: CallbackQuery,
    callback_data: InboxCb,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.set_state(InboxStates.waiting_for_text)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "✍️ Напиши заметку, идею или ссылку для инбокса (до 1000 символов):",
            reply_markup=fsm_cancel_kb(
                back_callback=InboxCb(action="page", page=callback_data.page).pack(),
                back_label="⬅️ Назад",
            ),
        )


@router.message(
    InboxStates.waiting_for_text,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_inbox_save(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    raw = (message.text or "").strip()
    if not raw:
        await message.answer("Пустую заметку сохранить нельзя. Напиши текст:")
        return
    if len(raw) > MAX_INBOX_LEN:
        await message.answer(
            f"Слишком длинная заметка ({len(raw)} симв.) — лимит {MAX_INBOX_LEN} символов:"
        )
        return

    await state.clear()
    await InboxRepository(session).create(user.id, raw)
    text, kb = await build_inbox_view(session, user, page=1)
    await message.answer("📥 Заметка сохранена в инбокс.")
    await message.answer(text, reply_markup=kb)


@router.callback_query(InboxCb.filter(F.action == "to_task"))
async def cb_inbox_to_task(
    callback: CallbackQuery,
    callback_data: InboxCb,
    session: AsyncSession,
    user: User,
) -> None:
    inbox_repo = InboxRepository(session)
    moved_task = await inbox_repo.move_to_task(callback_data.id, user.id)
    if moved_task is None:
        await callback.answer("Заметка уже обработана.")
    else:
        await callback.answer("Перенёс в «Задачи» ➡️")

    if callback.message:
        text, kb = await build_inbox_view(session, user, page=callback_data.page)
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(InboxCb.filter(F.action == "delete"))
async def cb_inbox_delete(
    callback: CallbackQuery,
    callback_data: InboxCb,
    session: AsyncSession,
    user: User,
) -> None:
    inbox_repo = InboxRepository(session)
    deleted = await inbox_repo.delete(callback_data.id, user.id)
    await callback.answer("Удалено 🗑" if deleted else "Уже удалено")

    if callback.message:
        text, kb = await build_inbox_view(session, user, page=callback_data.page)
        await safe_edit_text(callback.message, text, reply_markup=kb)
