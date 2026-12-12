"""Settings handlers: timezone, daily digest toggle/hour, guide, retro & templates."""

from __future__ import annotations

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.handlers.start import HELP_CHEATSHEET_HTML
from app.bot.keyboards.callbacks import SettingsCb
from app.bot.keyboards.inline import (
    digest_hours_kb,
    fsm_cancel_kb,
    help_kb,
    retro_kb,
    settings_menu_kb,
    templates_list_kb,
    timezone_picker_kb,
)
from app.bot.keyboards.reply import BTN_SETTINGS, MAIN_MENU_BUTTONS
from app.bot.states import SettingsStates
from app.config import get_settings
from app.db.models import User
from app.db.repositories.templates import TemplateRepository
from app.db.repositories.users import UserRepository
from app.services.formatting import esc, parse_int_in_range
from app.services.retro import generate_retrospective, render_retrospective_text
from app.services.telegram import safe_edit_text
from app.services.timezone import is_valid_timezone, now_local

router = Router(name="settings")


def render_settings_text(user: User) -> str:
    local_time = now_local(user.timezone).strftime("%H:%M")
    digest_line = (
        f"включён, каждый день в <b>{user.digest_hour:02d}:00</b>"
        if user.digest_hour is not None
        else "<b>выключен</b>"
    )
    return (
        "⚙️ <b>Настройки</b>\n\n"
        "<blockquote>"
        f"Часовой пояс: <b>{esc(user.timezone)}</b> (сейчас {local_time})\n"
        f"Утренняя сводка: {digest_line}\n"
        "Итоги недели: каждое воскресенье в 20:00"
        "</blockquote>"
    )


@router.message(F.text == BTN_SETTINGS)
@router.message(Command("settings"))
async def show_settings(
    message: Message,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    await message.answer(
        render_settings_text(user),
        reply_markup=settings_menu_kb(user),
    )


@router.callback_query(SettingsCb.filter(F.action == "menu"))
async def cb_settings_menu(
    callback: CallbackQuery,
    user: User,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_settings_text(user),
            reply_markup=settings_menu_kb(user),
        )


@router.callback_query(SettingsCb.filter(F.action == "help"))
async def cb_settings_help(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    if callback.message:
        await safe_edit_text(
            callback.message,
            HELP_CHEATSHEET_HTML,
            reply_markup=help_kb(),
        )


@router.callback_query(SettingsCb.filter(F.action == "tz_menu"))
async def cb_tz_menu(callback: CallbackQuery) -> None:
    await callback.answer()
    if callback.message:
        await safe_edit_text(
            callback.message,
            "🌍 <b>Часовой пояс</b>\n\n"
            "<blockquote>Выбери город из списка или введи IANA-название вручную (например, <code>Europe/Moscow</code>).</blockquote>",
            reply_markup=timezone_picker_kb(onboarding=False),
        )


@router.callback_query(SettingsCb.filter(F.action == "tz_set"))
async def cb_tz_set(
    callback: CallbackQuery,
    callback_data: SettingsCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    tz_name = callback_data.value
    if not is_valid_timezone(tz_name):
        await callback.answer("Неизвестный часовой пояс.", show_alert=True)
        return

    updated = await UserRepository(session).update_timezone(user.id, tz_name)
    if updated is not None:
        user = updated
    await callback.answer(f"Часовой пояс: {user.timezone} ✅")
    if callback.message:
        if callback_data.onboarding:
            local_time = now_local(user.timezone).strftime("%H:%M")
            await safe_edit_text(
                callback.message,
                f"✅ <b>Готово!</b> Часовой пояс: <b>{esc(user.timezone)}</b> ({local_time})\n\n"
                "<blockquote>Нажми <b>«📋 Задачи»</b> внизу или напиши <code>/add первая задача</code>.</blockquote>",
            )
        else:
            await safe_edit_text(
                callback.message,
                render_settings_text(user),
                reply_markup=settings_menu_kb(user),
            )


@router.callback_query(SettingsCb.filter(F.action == "tz_custom"))
async def cb_tz_custom(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.answer()
    await state.set_state(SettingsStates.waiting_for_custom_timezone)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "✍️ <b>Свой часовой пояс</b>\n\n"
            "Введи пояс в формате IANA (например: <code>Europe/Moscow</code>, <code>Asia/Almaty</code>, <code>America/New_York</code>):",
            reply_markup=fsm_cancel_kb(
                back_callback=SettingsCb(action="tz_menu").pack(),
                back_label="⬅️ К поясам",
            ),
        )


@router.message(
    SettingsStates.waiting_for_custom_timezone,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_tz_custom(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    tz_name = (message.text or "").strip()
    if not is_valid_timezone(tz_name):
        await message.answer(
            "Не узнал такой пояс. Нужен формат IANA, например <code>Europe/Moscow</code> или <code>UTC</code>:"
        )
        return

    await state.clear()
    updated = await UserRepository(session).update_timezone(user.id, tz_name)
    if updated is not None:
        user = updated
    await message.answer(
        f"✅ Часовой пояс обновлён: <b>{esc(user.timezone)}</b>\n\n"
        + render_settings_text(user),
        reply_markup=settings_menu_kb(user),
    )


@router.callback_query(SettingsCb.filter(F.action == "digest_toggle"))
async def cb_digest_toggle(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
) -> None:
    default_hour = get_settings().default_digest_hour
    fallback_hour = default_hour if default_hour is not None else 9
    new_hour = None if user.digest_hour is not None else fallback_hour
    updated = await UserRepository(session).update_digest_hour(user.id, new_hour)
    if updated is not None:
        user = updated

    toast = (
        f"Сводка включена ({user.digest_hour:02d}:00) 🔔"
        if user.digest_hour is not None
        else "Сводка выключена 🔕"
    )
    await callback.answer(toast)
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_settings_text(user),
            reply_markup=settings_menu_kb(user),
        )


@router.callback_query(SettingsCb.filter(F.action == "digest_hours"))
async def cb_digest_hours(
    callback: CallbackQuery,
    user: User,
) -> None:
    await callback.answer()
    if callback.message:
        await safe_edit_text(
            callback.message,
            f"🕒 <b>Время утренней сводки</b>\n\n"
            f"<blockquote>Выбери час по часовому поясу <b>{esc(user.timezone)}</b>:</blockquote>",
            reply_markup=digest_hours_kb(user.digest_hour),
        )


@router.callback_query(SettingsCb.filter(F.action == "digest_set"))
async def cb_digest_set(
    callback: CallbackQuery,
    callback_data: SettingsCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    if callback_data.value == "off":
        new_hour: int | None = None
    else:
        parsed_hour = parse_int_in_range(callback_data.value, 0, 23)
        if parsed_hour is None:
            await callback.answer("Некорректный час.", show_alert=True)
            return
        new_hour = parsed_hour

    updated = await UserRepository(session).update_digest_hour(user.id, new_hour)
    if updated is not None:
        user = updated

    toast = (
        f"Сводка настроена на {user.digest_hour:02d}:00 🔔"
        if user.digest_hour is not None
        else "Сводка выключена 🔕"
    )
    await callback.answer(toast)
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_settings_text(user),
            reply_markup=settings_menu_kb(user),
        )


@router.callback_query(SettingsCb.filter(F.action == "retro"))
async def cb_settings_open_retro(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    retro, stats, _ = await generate_retrospective(session, user)
    if callback.message:
        await safe_edit_text(
            callback.message,
            render_retrospective_text(retro, stats),
            reply_markup=retro_kb(retro.id, has_answer=bool(retro.reflection_answer)),
        )


@router.callback_query(SettingsCb.filter(F.action == "templates"))
async def cb_settings_open_templates(
    callback: CallbackQuery,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    await callback.answer()
    templates = await TemplateRepository(session).list_available(user.id)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "📦 <b>Шаблоны</b>\n\n"
            "<blockquote>★ — готовые пресеты · 👤 — твои шаблоны.\nВыбери шаблон для запуска в 1 клик.</blockquote>",
            reply_markup=templates_list_kb(templates),
        )
