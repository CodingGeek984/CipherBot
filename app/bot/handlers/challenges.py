"""Social contour handlers: Duels, Team Challenges, Check-ins, Join by code, Support pings."""

from __future__ import annotations

from aiogram import Bot, F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot.keyboards.callbacks import ChallengeCb
from app.bot.keyboards.inline import (
    PAGE_SIZE,
    challenge_detail_kb,
    challenge_goal_type_kb,
    challenge_share_kb,
    challenge_type_kb,
    challenges_menu_kb,
    fsm_cancel_kb,
)
from app.bot.keyboards.reply import BTN_CHALLENGES, MAIN_MENU_BUTTONS
from app.bot.states import ChallengeStates
from app.db.models import (
    Challenge,
    ChallengeGoalType,
    ChallengeStatus,
    ChallengeType,
    User,
)
from app.db.repositories.challenges import ChallengeRepository
from app.services.challenges import (
    build_invite_link,
    checkin_challenge,
    create_challenge,
    get_supportable_members,
    join_challenge_by_code,
    render_challenge_text,
    send_support_ping,
)
from app.services.formatting import (
    MAX_CHALLENGE_TITLE_LEN,
    TELEGRAM_CALLBACK_ANSWER_MAX_LEN,
    esc,
    paginate_items,
    parse_int_in_range,
    truncate,
)
from app.services.telegram import get_bot_username, safe_edit_text, safe_send_message
from app.services.timezone import today_local

router = Router(name="challenges")


def _can_user_checkin(challenge: Challenge, user: User) -> bool:
    if challenge.status != ChallengeStatus.ACTIVE.value:
        return False
    member = next((m for m in challenge.members if m.user_id == user.id), None)
    if member is None:
        return False
    if challenge.goal_type == ChallengeGoalType.DAYS.value:
        return member.last_checkin_date != today_local(user.timezone)
    return True


async def _build_challenges_list(
    session: AsyncSession, user: User, *, active_only: bool = True, page: int = 1
) -> tuple[str, InlineKeyboardMarkup]:
    repo = ChallengeRepository(session)
    all_challenges = await repo.list_for_user(user.id, active_only=active_only)
    if active_only:
        filtered = all_challenges
        title = "🏆 <b>Челленджи</b>"
        empty_msg = (
            "Активных челленджей пока нет.\n"
            "Нажми «⚔️ Новая дуэль» или «🤝 Команда», чтобы начать с друзьями."
        )
    else:
        filtered = [
            c for c in all_challenges if c.status == ChallengeStatus.FINISHED.value
        ]
        title = "🏁 <b>Завершённые челленджи</b>"
        empty_msg = "Завершённых челленджей пока нет."

    page_items, safe_page, total_pages = paginate_items(filtered, page, PAGE_SIZE)
    page_suffix = f" · стр. {safe_page}/{total_pages}" if total_pages > 1 else ""
    lines = [
        f"{title}{page_suffix}",
        "",
        "<blockquote>Дуэли 1 на 1 и командный котёл с друзьями.</blockquote>",
        "",
    ]
    if not filtered:
        lines.append(empty_msg)
    else:
        lines.append("Выбери челлендж, чтобы открыть прогресс:")
    return "\n".join(lines), challenges_menu_kb(
        page_items,
        show_finished_btn=active_only,
        page=safe_page,
        total_pages=total_pages,
    )


async def _render_challenge_card(
    challenge: Challenge, user: User, bot: Bot
) -> tuple[str, InlineKeyboardMarkup]:
    bot_username = await get_bot_username(bot)
    text = render_challenge_text(challenge, user, bot_username)
    kb = challenge_detail_kb(
        challenge,
        can_checkin=_can_user_checkin(challenge, user),
        supportable_members=get_supportable_members(challenge, user.id),
    )
    return text, kb


@router.message(F.text == BTN_CHALLENGES)
@router.message(Command("challenges"))
async def show_challenges(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await state.clear()
    text, kb = await _build_challenges_list(session, user, active_only=True)
    await message.answer(text, reply_markup=kb)


@router.callback_query(ChallengeCb.filter(F.action == "list"))
async def cb_challenges_list(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    text, kb = await _build_challenges_list(
        session, user, active_only=True, page=callback_data.page
    )
    if callback.message:
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(ChallengeCb.filter(F.action == "finished_list"))
async def cb_challenges_finished_list(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    session: AsyncSession,
    user: User,
) -> None:
    await callback.answer()
    text, kb = await _build_challenges_list(
        session, user, active_only=False, page=callback_data.page
    )
    if callback.message:
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(ChallengeCb.filter(F.action == "share"))
async def cb_challenge_share(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    session: AsyncSession,
    bot: Bot,
) -> None:
    challenge = await ChallengeRepository(session).get_by_id(callback_data.id)
    if challenge is None:
        await callback.answer("Челлендж не найден.", show_alert=True)
        return
    await callback.answer()
    bot_username = await get_bot_username(bot)
    link = build_invite_link(bot_username, challenge.invite_code)
    share_lines = [
        f"📋 <b>Приглашение в челлендж «{esc(challenge.title)}»</b>",
        "",
        "<blockquote>Нажми на ссылку или код ниже, чтобы скопировать и отправить друзьям.</blockquote>",
        "",
    ]
    if link:
        share_lines.append(f"🔗 <code>{esc(link)}</code>")
    share_lines.append(f"🔑 Код: <code>{esc(challenge.invite_code)}</code>")
    if callback.message:
        await safe_edit_text(
            callback.message,
            "\n".join(share_lines),
            reply_markup=challenge_share_kb(challenge.id),
        )


@router.callback_query(ChallengeCb.filter(F.action == "view"))
async def cb_challenge_view(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    await state.clear()
    repo = ChallengeRepository(session)
    challenge = await repo.get_by_id(callback_data.id)
    if challenge is None:
        await callback.answer("Челлендж не найден.", show_alert=True)
        return
    await callback.answer()
    text, kb = await _render_challenge_card(challenge, user, bot)
    if callback.message:
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(ChallengeCb.filter(F.action == "checkin"))
async def cb_challenge_checkin(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    session: AsyncSession,
    user: User,
    bot: Bot,
) -> None:
    result = await checkin_challenge(session, challenge_id=callback_data.id, user=user)
    if result is None:
        await callback.answer("Челлендж не найден или ты не участник.", show_alert=True)
        return

    await callback.answer(result.message, show_alert=not result.changed)

    if result.finished_now:
        is_team = result.challenge.type == ChallengeType.TEAM.value
        finish_text = (
            f"🎉 <b>Командная цель достигнута!</b>\n"
            f"Челлендж «<b>{esc(result.challenge.title)}</b>» успешно завершён — "
            f"{esc(user.display_name)} закрыл финальную отметку!"
            if is_team
            else f"🏆 <b>Дуэль завершена!</b>\n"
            f"В челлендже «<b>{esc(result.challenge.title)}</b>» финишную черту пересёк "
            f"<b>{esc(user.display_name)}</b>!"
        )
        for member in result.challenge.members:
            if member.user_id == user.id:
                continue
            await safe_send_message(bot, member.user_id, finish_text)

    text, kb = await _render_challenge_card(result.challenge, user, bot)
    if callback.message:
        await safe_edit_text(callback.message, text, reply_markup=kb)


@router.callback_query(ChallengeCb.filter(F.action == "support"))
async def cb_challenge_support(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    session: AsyncSession,
    user: User,
    bot: Bot,
) -> None:
    target_member_id = parse_int_in_range(callback_data.extra, 1, 2_147_483_647)
    if target_member_id is None:
        await callback.answer("Некорректный участник.")
        return

    res = await send_support_ping(
        session,
        challenge_id=callback_data.id,
        sender=user,
        target_member_id=target_member_id,
    )
    if not res.allowed:
        await callback.answer(
            truncate(res.message, TELEGRAM_CALLBACK_ANSWER_MAX_LEN), show_alert=True
        )
        return

    if res.target_user_id is not None:
        delivered = await safe_send_message(
            bot,
            res.target_user_id,
            f"⚡ <b>Поддержка от {esc(user.display_name)}!</b>\n\n"
            f"Друг напоминает про челлендж «<b>{esc(res.challenge_title)}</b>» — "
            "ещё есть время отметиться сегодня и удержать темп 💪",
        )
        if not delivered:
            await callback.answer(
                "Не удалось доставить пинг (возможно, друг остановил бота).",
                show_alert=True,
            )
            return

    await callback.answer(
        truncate(res.message, TELEGRAM_CALLBACK_ANSWER_MAX_LEN), show_alert=False
    )


# --- Create Challenge FSM ---


@router.callback_query(ChallengeCb.filter(F.action == "create_start"))
async def cb_challenge_create_start(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.clear()
    if callback.message:
        await safe_edit_text(
            callback.message,
            "🏆 <b>Новый челлендж</b>\n\nВыбери формат:",
            reply_markup=challenge_type_kb(),
        )


@router.callback_query(ChallengeCb.filter(F.action == "pick_type"))
async def cb_challenge_pick_type(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    state: FSMContext,
) -> None:
    if callback_data.extra not in {ChallengeType.DUEL.value, ChallengeType.TEAM.value}:
        await callback.answer("Неизвестный тип.")
        return
    await callback.answer()
    await state.clear()
    await state.update_data(ch_type=callback_data.extra)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "🎯 Что будем считать в этом челлендже?",
            reply_markup=challenge_goal_type_kb(),
        )


@router.callback_query(ChallengeCb.filter(F.action == "pick_goal"))
async def cb_challenge_pick_goal(
    callback: CallbackQuery,
    callback_data: ChallengeCb,
    state: FSMContext,
) -> None:
    if callback_data.extra not in {
        ChallengeGoalType.DAYS.value,
        ChallengeGoalType.TASKS.value,
    }:
        await callback.answer("Неизвестный тип цели.")
        return
    await callback.answer()
    await state.update_data(ch_goal_type=callback_data.extra)
    await state.set_state(ChallengeStates.waiting_for_title)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "✍️ Придумай короткое название челленджа (например: «7 дней без сахара», до 120 символов):",
            reply_markup=fsm_cancel_kb(
                back_callback=ChallengeCb(action="list", page=1).pack(),
                back_label="⬅️ К челленджам",
            ),
        )


@router.message(
    ChallengeStates.waiting_for_title,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_challenge_title(message: Message, state: FSMContext) -> None:
    title = (message.text or "").strip()
    if not title:
        await message.answer("Название не должно быть пустым. Напиши ещё раз:")
        return
    if len(title) > MAX_CHALLENGE_TITLE_LEN:
        await message.answer(
            f"Слишком длинное название ({len(title)} симв.) — сократи до {MAX_CHALLENGE_TITLE_LEN} символов:"
        )
        return
    await state.update_data(ch_title=title)
    await state.set_state(ChallengeStates.waiting_for_duration)
    await message.answer(
        "📅 На сколько дней запускаем челлендж? Введи число от 1 до 365 (например, <code>7</code>, <code>14</code> или <code>30</code>):",
        reply_markup=fsm_cancel_kb(
            back_callback=ChallengeCb(action="list", page=1).pack(),
            back_label="⬅️ К челленджам",
        ),
    )


@router.message(
    ChallengeStates.waiting_for_duration,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_challenge_duration(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    duration = parse_int_in_range(message.text, 1, 365)
    if duration is None:
        await message.answer("Введи целое число дней от 1 до 365:")
        return

    data = await state.get_data()
    ch_type = str(data.get("ch_type", ChallengeType.DUEL.value))
    ch_goal_type = str(data.get("ch_goal_type", ChallengeGoalType.DAYS.value))
    ch_title = str(data.get("ch_title", "Новый челлендж"))

    # For a personal duel by days, target_value naturally equals duration_days
    if ch_type == ChallengeType.DUEL.value and ch_goal_type == ChallengeGoalType.DAYS.value:
        await state.clear()
        challenge = await create_challenge(
            session,
            creator=user,
            title=ch_title,
            challenge_type=ch_type,
            goal_type=ch_goal_type,
            target_value=duration,
            duration_days=duration,
        )
        text, kb = await _render_challenge_card(challenge, user, bot)
        await message.answer("🎉 Дуэль создана! Отправь ссылку или код друзьям:")
        await message.answer(text, reply_markup=kb)
        return

    await state.update_data(ch_duration=duration)
    await state.set_state(ChallengeStates.waiting_for_target)

    if ch_type == ChallengeType.TEAM.value and ch_goal_type == ChallengeGoalType.DAYS.value:
        prompt = "🎯 Какая общая цель по засчитанным дням на всю команду? (например, <code>30</code>):"
    elif ch_type == ChallengeType.TEAM.value:
        prompt = "🎯 Сколько общих задач нужно закрыть всей командой? (например, <code>50</code>):"
    else:
        prompt = "🎯 Сколько задач цель на каждого участника? (например, <code>20</code>):"

    await message.answer(
        prompt,
        reply_markup=fsm_cancel_kb(
            back_callback=ChallengeCb(action="list", page=1).pack(),
            back_label="⬅️ К челленджам",
        ),
    )


@router.message(
    ChallengeStates.waiting_for_target,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_challenge_target(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    target = parse_int_in_range(message.text, 1, 10000)
    if target is None:
        await message.answer("Введи целое положительное число (от 1 до 10000):")
        return

    data = await state.get_data()
    await state.clear()

    challenge = await create_challenge(
        session,
        creator=user,
        title=str(data.get("ch_title", "Челлендж")),
        challenge_type=str(data.get("ch_type", ChallengeType.TEAM.value)),
        goal_type=str(data.get("ch_goal_type", ChallengeGoalType.DAYS.value)),
        target_value=target,
        duration_days=int(data.get("ch_duration", 7)),
    )
    text, kb = await _render_challenge_card(challenge, user, bot)
    await message.answer("🎉 Челлендж создан! Делись ссылкой или кодом с друзьями:")
    await message.answer(text, reply_markup=kb)


# --- Join by Invite Code ---


@router.callback_query(ChallengeCb.filter(F.action == "join_prompt"))
async def cb_challenge_join_prompt(
    callback: CallbackQuery,
    state: FSMContext,
) -> None:
    await callback.answer()
    await state.set_state(ChallengeStates.waiting_for_invite_code)
    if callback.message:
        await safe_edit_text(
            callback.message,
            "🔑 Введи короткий код приглашения в челлендж:",
            reply_markup=fsm_cancel_kb(
                back_callback=ChallengeCb(action="list", page=1).pack(),
                back_label="⬅️ Назад",
            ),
        )


@router.message(
    ChallengeStates.waiting_for_invite_code,
    F.text,
    ~F.text.in_(MAIN_MENU_BUTTONS),
    ~F.text.startswith("/"),
)
async def fsm_challenge_join_code(
    message: Message,
    session: AsyncSession,
    user: User,
    state: FSMContext,
    bot: Bot,
) -> None:
    code = (message.text or "").strip()
    await state.clear()
    challenge, joined_now, info_msg = await join_challenge_by_code(
        session, user=user, invite_code=code
    )
    if challenge is None:
        await message.answer(f"😕 {esc(info_msg)}")
        return

    if joined_now and challenge.creator_id != user.id:
        await safe_send_message(
            bot,
            challenge.creator_id,
            f"🎉 <b>{esc(user.display_name)}</b> присоединился к челленджу "
            f"«<b>{esc(challenge.title)}</b>»!",
        )

    text, kb = await _render_challenge_card(challenge, user, bot)
    await message.answer(esc(info_msg))
    await message.answer(text, reply_markup=kb)
