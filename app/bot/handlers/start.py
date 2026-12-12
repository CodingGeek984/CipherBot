"""Start, deep link (/start ch_<code>), help cheat-sheet, and cancel handlers."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.callbacks import FsmCancelCb, NoopCb
from app.bot.keyboards.inline import challenge_detail_kb, timezone_picker_kb
from app.bot.keyboards.reply import main_menu_kb
from app.db.models import ChallengeGoalType, ChallengeStatus, User
from app.services.challenges import (
    get_supportable_members,
    join_challenge_by_code,
    render_challenge_text,
)
from app.services.formatting import esc
from app.services.telegram import get_bot_username, safe_edit_text, safe_send_message
from app.services.timezone import today_local

router = Router(name="start")

HELP_CHEATSHEET_HTML = (
    "❓ <b>Как пользоваться CipherBot</b>\n\n"
    "<blockquote>"
    "1. <b>📋 Задачи</b> — записывай дела (или <code>/add текст</code>) и закрывай в 1 тап.\n"
    "2. <b>⏱ Фокус</b> — запускай спринт 25/50 мин (или <code>/focus 25</code>) и отмечай задачу по сигналу.\n"
    "3. <b>📥 Инбокс</b> — скидывай быстрые мысли (<code>/inbox идея</code>), потом переноси в задачи.\n"
    "4. <b>🏆 Челленджи</b> — соревнуйся с друзьями 1 на 1 или в «общем котле» по ссылке.\n"
    "5. <b>⚙️ Настройки</b> — выбери часовой пояс и время утренней сводки."
    "</blockquote>"
)


@router.message(CommandStart())
async def cmd_start(
    message: Message,
    command: CommandObject,
    session: AsyncSession,
    user: User,
    is_new_user: bool,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    args = (command.args or "").strip()

    # Handle challenge deep link: /start ch_<invite_code>
    if args.startswith("ch_") and len(args) > 3:
        challenge, joined_now, info_msg = await join_challenge_by_code(
            session, user=user, invite_code=args
        )
        await message.answer(
            f"👋 Привет, <b>{esc(user.display_name)}</b>!\n{esc(info_msg)}",
            reply_markup=main_menu_kb(),
        )
        if challenge is not None:
            if joined_now and challenge.creator_id != user.id:
                await safe_send_message(
                    bot,
                    challenge.creator_id,
                    f"🎉 <b>{esc(user.display_name)}</b> присоединился к челленджу "
                    f"«<b>{esc(challenge.title)}</b>» по ссылке!",
                )
            bot_username = await get_bot_username(bot)
            viewer_member = next(
                (m for m in challenge.members if m.user_id == user.id), None
            )
            can_checkin = False
            if (
                viewer_member is not None
                and challenge.status == ChallengeStatus.ACTIVE.value
            ):
                if challenge.goal_type == ChallengeGoalType.DAYS.value:
                    can_checkin = viewer_member.last_checkin_date != today_local(
                        user.timezone
                    )
                else:
                    can_checkin = True
            supportable = get_supportable_members(challenge, user.id)
            await message.answer(
                render_challenge_text(challenge, user, bot_username),
                reply_markup=challenge_detail_kb(
                    challenge,
                    can_checkin=can_checkin,
                    supportable_members=supportable,
                ),
            )
            if is_new_user:
                await message.answer(
                    "🌍 <b>Часовой пояс</b>\n\n"
                    "<blockquote>Выбери город, чтобы таймер и напоминания шли по твоему времени.</blockquote>",
                    reply_markup=timezone_picker_kb(onboarding=True),
                )
        return

    welcome = (
        f"👋 <b>Привет, {esc(user.display_name)}!</b>\n"
        "Я <b>CipherBot</b> — твой личный трекер задач, фокуса и челленджей с друзьями.\n\n"
        "<b>Что я умею:</b>\n"
        "• 📋 <b>Задачи</b> — вести список дел и закрывать их в 1 нажатие (или быстро: <code>/add текст</code>)\n"
        "• ⏱ <b>Фокус</b> — запускать спринты на 25/50 минут с привязкой к задаче (<code>/focus 25</code>)\n"
        "• 📥 <b>Инбокс</b> — ловить мысли и ссылки на лету, чтобы потом превратить их в задачи (<code>/inbox идея</code>)\n"
        "• 🏆 <b>Челленджи</b> — устраивать дуэли 1 на 1 или командные цели с друзьями по ссылке\n"
        "• ⚙️ <b>Настройки</b> — присылать утреннюю сводку дня и подводить итоги недели\n\n"
        "<blockquote>С чего начать: выбери раздел в меню ниже или сразу напиши "
        "<code>/add купить кофе</code>.</blockquote>"
    )
    await message.answer(welcome, reply_markup=main_menu_kb())

    if is_new_user:
        await message.answer(
            "🌍 <b>Выбери часовой пояс</b>\n\n"
            "<blockquote>Нужен для точных напоминаний и отсчёта дней в челленджах.</blockquote>",
            reply_markup=timezone_picker_kb(onboarding=True),
        )


@router.message(Command("help"))
async def cmd_help(message: Message, state: FSMContext) -> None:
    await state.clear()
    await message.answer(HELP_CHEATSHEET_HTML, reply_markup=main_menu_kb())


@router.message(Command("cancel"))
async def cmd_cancel(message: Message, state: FSMContext) -> None:
    current = await state.get_state()
    await state.clear()
    if current:
        await message.answer("✖️ Действие отменено.", reply_markup=main_menu_kb())
    else:
        await message.answer("Сейчас нет активного ввода.", reply_markup=main_menu_kb())


@router.callback_query(FsmCancelCb.filter(F.action == "cancel"))
async def cb_fsm_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await state.clear()
    await callback.answer("Отменено")
    if callback.message:
        await safe_edit_text(callback.message, "✖️ Ввод отменён.")


@router.callback_query(NoopCb.filter())
async def cb_noop(callback: CallbackQuery) -> None:
    await callback.answer()
