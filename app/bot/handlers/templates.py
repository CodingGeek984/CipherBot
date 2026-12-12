"""Templates handlers: browse system/user presets, launch in 1 click, save tasks as template."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.challenges import _render_challenge_card
from app.bot.handlers.tasks import build_tasks_view
from app.bot.keyboards.callbacks import TemplateCb
from app.bot.keyboards.inline import fsm_cancel_kb, template_detail_kb, templates_list_kb
from app.bot.keyboards.reply import MAIN_MENU_BUTTONS
from app.bot.states import TemplateStates
from app.db.models import Template, TemplateCategory, User
from app.db.repositories.templates import TemplateRepository
from app.services.formatting import (
    MAX_TEMPLATE_TITLE_LEN,
    clamp_html_message,
    esc,
    fmt_days,
    fmt_tasks,
    truncate,
)
from app.services.telegram import safe_edit_text
from app.services.templates import (
    apply_challenge_template,
    apply_tasks_template,
    extract_challenge_params,
    extract_task_items,
    save_current_tasks_as_template,
)

router = Router(name="templates")


def _render_templates_header() -> str:
    return (
        "📦 <b>Шаблоны</b>\n\n"
        "<blockquote>★ — готовые пресеты · 👤 — твои шаблоны.\n"
        "Выбери шаблон для запуска в 1 клик.</blockquote>"
    )


def _render_template_detail(template: Template) -> str:
    scope = "Системный пресет ★" if template.user_id is None else "Твой шаблон 👤"
    if template.category == TemplateCategory.TASKS.value:
        items = extract_task_items(template.payload)
        lines = [
            f"📋 <b>{esc(template.title)}</b>",
            f"<i>{scope} · Набор задач ({len(items)})</i>",
            "",
        ]
        if items:
            for idx, item in enumerate(items, start=1):
                lines.append(f"{idx}. {esc(truncate(item, 200))}")
        else:
            lines.append("<i>Список задач пуст.</i>")
        return clamp_html_message("\n".join(lines))

    params = extract_challenge_params(template.payload, template.title)
    type_str = "Командный («Общий котёл»)" if params.challenge_type == "team" else "Дуэль"
    goal_str = (
        fmt_days(params.target_value)
        if params.goal_type == "days"
        else fmt_tasks(params.target_value)
    )
    return (
        f"🏆 <b>{esc(template.title)}</b>\n"
        f"<i>{scope} · Пресет челленджа</i>\n\n"
        "<blockquote>"
        f"Формат: <b>{type_str}</b>\n"
        f"Длительность: <b>{fmt_days(params.duration_days)}</b>\n"
        f"Цель: <b>{goal_str}</b>"
        "</blockquote>"
    )


@router.message(Command("templates"))
async def cmd_templates(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    templates = await TemplateRepository(session).list_available(user.id)
    await message.answer(
        _render_templates_header(),
        reply_markup=templates_list_kb(templates),
    )


@router.callback_query(TemplateCb.filter(F.action == "list"))
async def cb_templates_list(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    templates = await TemplateRepository(session).list_available(user.id)
    if callback.message:
        await safe_edit_text(
            callback.message,
            _render_templates_header(),
            reply_markup=templates_list_kb(templates),
        )


@router.callback_query(TemplateCb.filter(F.action == "view"))
async def cb_template_view(
    callback: CallbackQuery,
    callback_data: TemplateCb,
    session: AsyncSession,
    user: User,
) -> None:
    tpl = await TemplateRepository(session).get_by_id(callback_data.id)
    if tpl is None or (tpl.user_id is not None and tpl.user_id != user.id):
        await callback.answer("Шаблон не найден.", show_alert=True)
        return
    await callback.answer()
    if callback.message:
        await safe_edit_text(
            callback.message,
            _render_template_detail(tpl),
            reply_markup=template_detail_kb(tpl, user.id),
        )


@router.callback_query(TemplateCb.filter(F.action == "apply"))
async def cb_template_apply(
    callback: CallbackQuery,
    callback_data: TemplateCb,
    session: AsyncSession,
    user: User,
    bot: Bot,
) -> None:
    tpl = await TemplateRepository(session).get_by_id(callback_data.id)
    if tpl is None or (tpl.user_id is not None and tpl.user_id != user.id):
        await callback.answer("Шаблон не найден.", show_alert=True)
        return

    if tpl.category == TemplateCategory.TASKS.value:
        created = await apply_tasks_template(session, user=user, template=tpl)
        if not created:
            await callback.answer("В шаблоне нет задач.", show_alert=True)
            return
        await callback.answer(f"Добавил {len(created)} задач в «Задачи» 🚀")
        if callback.message:
            text, kb = await build_tasks_view(session, user, page=1)
            await safe_edit_text(callback.message, text, reply_markup=kb)
        return

    challenge = await apply_challenge_template(session, user=user, template=tpl)
    await callback.answer("Челлендж запущен! 🚀")
    if callback.message:
        text, kb = await _render_challenge_card(challenge, user, bot)
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(TemplateCb.filter(F.action == "delete"))
async def cb_template_delete(
    callback: CallbackQuery,
    callback_data: TemplateCb,
    session: AsyncSession,
    user: User,
) -> None:
    repo = TemplateRepository(session)
    deleted = await repo.delete_user_template(callback_data.id, user.id)
    await callback.answer(
        "Шаблон удалён 🗑" if deleted else "Системный шаблон удалить нельзя."
    )
    templates = await repo.list_available(user.id)
    if callback.message:
        await safe_edit_text(
            callback.message,
            _render_templates_header(),
            reply_markup=templates_list_kb(templates),
        )


@router.callback_query(TemplateCb.filter(F.action == "save_tasks"))
async def cb_template_save_tasks_prompt(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.set_state(TemplateStates.waiting_for_title)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "💾 <b>Новый шаблон</b>\n\n"
            "Как назвать шаблон из твоих текущих задач? Напиши название (до 120 символов):",
            reply_markup=fsm_cancel_kb(
                back_callback=TemplateCb(action="list").pack(),
                back_label="⬅️ К шаблонам",
            ),
        )


@router.message(
    TemplateStates.waiting_for_title,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_template_save_tasks(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    title = (message.text or "").strip()
    if not title:
        await message.answer("Название не может быть пустым. Напиши название шаблона:")
        return
    if len(title) > MAX_TEMPLATE_TITLE_LEN:
        await message.answer(
            f"Слишком длинное название ({len(title)} симв.) — сократи до {MAX_TEMPLATE_TITLE_LEN} символов:"
        )
        return

    await state.clear()
    tpl, info = await save_current_tasks_as_template(
        session, user=user, title=title
    )
    await message.answer(f"{'✅ ' if tpl else '😕 '}{esc(info)}")
    if tpl is not None:
        templates = await TemplateRepository(session).list_available(user.id)
        await message.answer(
            _render_templates_header(),
            reply_markup=templates_list_kb(templates),
        )
