"""Tests for HTML escaping, FSM reset on Reply menu, callback_data 64-byte limit, 4096-char limit, zero habits."""

from __future__ import annotations

from datetime import date, datetime, timezone
import pathlib
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram import Bot, Dispatcher
from aiogram.exceptions import TelegramBadRequest
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import EditMessageText
from aiogram.types import Chat, Message, Update, User as TgUser
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import register_handlers
from app.bot.handlers.inbox import build_inbox_view
from app.bot.handlers.tasks import build_tasks_view
from app.bot.keyboards.inline import (
    challenge_detail_kb,
    challenge_goal_type_kb,
    challenge_share_kb,
    challenge_type_kb,
    challenges_menu_kb,
    digest_hours_kb,
    focus_active_kb,
    focus_completed_kb,
    focus_duration_kb,
    focus_link_choice_kb,
    focus_pick_task_kb,
    fsm_cancel_kb,
    help_kb,
    inbox_kb,
    retro_kb,
    settings_menu_kb,
    tasks_kb,
    template_detail_kb,
    templates_list_kb,
    timezone_picker_kb,
)
from app.bot.keyboards.reply import (
    BTN_CHALLENGES,
    BTN_FOCUS,
    BTN_INBOX,
    BTN_SETTINGS,
    BTN_TODAY,
)
from app.bot.middlewares import DbSessionMiddleware, UserMiddleware
from app.bot.states import ChallengeStates, FocusStates, TaskStates
from app.db.models import (
    Challenge,
    ChallengeMember,
    FocusSession,
    InboxItem,
    Task,
    Template,
    User,
)
from app.db.repositories.inbox import InboxRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.users import UserRepository
from app.services.challenges import create_challenge, render_challenge_text
from app.services.formatting import (
    TELEGRAM_MAX_TEXT_LEN,
    clamp_html_message,
    esc,
    parse_int_in_range,
    render_progress_bar,
)
from app.services.telegram import safe_edit_text


def test_no_stubs_or_todo_and_all_routers_registered_without_habits() -> None:
    for path in sorted(pathlib.Path("app").rglob("*.py")):
        for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not re.search(
                r"\b(TODO|FIXME|NotImplementedError|pass)\b|в разработке",
                line,
                re.IGNORECASE,
            ), f"Forbidden marker in {path}:{lineno}: {line}"

    # Verify habits are completely absent from active bot handlers, keyboards, services, and scheduler
    for folder in ("app/bot", "app/scheduler", "app/services"):
        for path in sorted(pathlib.Path(folder).rglob("*.py")):
            text = path.read_text(encoding="utf-8").lower()
            assert "привыч" not in text, f"Habit mention found in {path}"
            assert "habit" not in text, f"Habit reference found in {path}"

    dp = Dispatcher()
    try:
        register_handlers(dp)
        expected = {
            p.stem
            for p in pathlib.Path("app/bot/handlers").glob("*.py")
            if p.stem != "__init__"
        }
        assert "habits" not in expected
        assert {r.name for r in dp.sub_routers} == expected
    finally:
        for r in list(dp.sub_routers):
            r._parent_router = None


def test_html_escaping_and_edge_case_parsers() -> None:
    dangerous = '<script>alert("xss")</script> & <b>bold</b> *md* _under_'
    escaped = esc(dangerous)
    assert "<script>" not in escaped
    assert "&lt;script&gt;" in escaped
    assert "&amp;" in escaped
    assert "&quot;" in escaped

    assert render_progress_bar(5, 0) == "░░░░░░░░░░ 0%"
    assert render_progress_bar(5, -10) == "░░░░░░░░░░ 0%"
    assert render_progress_bar(-3, 10) == "░░░░░░░░░░ 0%"
    assert render_progress_bar(6, 10) == "██████░░░░ 60%"
    assert render_progress_bar(999, 10) == "██████████ 100%"

    assert parse_int_in_range("25", 1, 240) == 25
    assert parse_int_in_range("0", 1, 240) is None
    assert parse_int_in_range("-5", 1, 240) is None
    assert parse_int_in_range("²", 1, 240) is None
    assert parse_int_in_range("٢٥", 1, 240) is None
    assert parse_int_in_range("241", 1, 240) is None
    assert parse_int_in_range("  ", 1, 240) is None


async def test_html_escaped_in_tasks_inbox_and_challenge_views(
    db_session: AsyncSession,
) -> None:
    payload = '<a href="evil">click</a> & <tag> *star* _u_'
    user, _ = await UserRepository(db_session).get_or_create(
        user_id=5001, username=None, full_name=payload
    )
    await TaskRepository(db_session).create(user.id, payload)
    await InboxRepository(db_session).create(user.id, payload)
    ch = await create_challenge(
        db_session,
        creator=user,
        title=payload,
        challenge_type="duel",
        goal_type="days",
        target_value=5,
        duration_days=5,
    )

    tasks_text, _ = await build_tasks_view(db_session, user, page=1)
    inbox_text, _ = await build_inbox_view(db_session, user)
    ch_text = render_challenge_text(ch, user, bot_username="CipherTestBot")

    for rendered in (tasks_text, inbox_text, ch_text):
        assert '<a href="evil">' not in rendered
        assert "<tag>" not in rendered
        assert "&lt;tag&gt;" in rendered
        assert len(rendered) <= TELEGRAM_MAX_TEXT_LEN


def test_long_message_clamped_below_4096_without_breaking_html() -> None:
    lines = [f"⬜️ <b>Задача #{i}</b>: " + ("текст " * 30) for i in range(60)]
    huge = "\n".join(lines)
    assert len(huge) > TELEGRAM_MAX_TEXT_LEN

    clamped = clamp_html_message(huge)
    assert len(clamped) <= TELEGRAM_MAX_TEXT_LEN
    assert clamped.count("<b>") == clamped.count("</b>")


def test_all_inline_keyboards_respect_64_byte_callback_data_limit() -> None:
    max_id = 2_147_483_647
    now = datetime.now(timezone.utc)
    user = User(
        id=999_999_999_999,
        username=None,
        full_name="Длинное Имя Пользователя",
        timezone="Asia/Yekaterinburg",
        digest_hour=9,
    )
    task = Task(id=max_id, user_id=user.id, text="Очень длинная задача " * 5, is_done=True)
    inbox_item = InboxItem(id=max_id, user_id=user.id, text="Длинная заметка " * 5)
    fs = FocusSession(
        id=max_id,
        user_id=user.id,
        duration_minutes=50,
        started_at=now,
        ends_at=now,
        status="active",
        linked_task_id=max_id,
    )
    ch = Challenge(
        id=max_id,
        creator_id=user.id,
        title="Очень длинный челлендж " * 4,
        type="team",
        goal_type="tasks",
        target_value=100,
        duration_days=30,
        invite_code="abcdefgh",
        status="active",
        start_date=date(2026, 12, 9),
        end_date=date(2027, 1, 8),
    )
    member = ChallengeMember(id=max_id, challenge_id=ch.id, user_id=user.id, progress=10)
    member.user = user
    tpl = Template(id=max_id, user_id=user.id, title="Шаблон", category="tasks", payload={"tasks": ["A"]})

    markups = [
        tasks_kb([task], delete_mode=False, page=2, total_pages=5, has_done_tasks=True),
        tasks_kb([task], delete_mode=True, page=1, total_pages=3, has_done_tasks=True),
        inbox_kb([inbox_item], page=2, total_pages=4, start_index=9),
        fsm_cancel_kb(back_callback="task:view:0:99"),
        focus_duration_kb(),
        focus_link_choice_kb(240, has_tasks=True),
        focus_pick_task_kb([task], 240),
        focus_active_kb(max_id),
        focus_completed_kb(fs),
        challenges_menu_kb([ch], show_finished_btn=True, page=2, total_pages=4),
        challenges_menu_kb([ch], show_finished_btn=False, page=1, total_pages=2),
        challenge_detail_kb(ch, can_checkin=True, supportable_members=[member]),
        challenge_share_kb(max_id),
        challenge_type_kb(),
        challenge_goal_type_kb(),
        templates_list_kb([tpl]),
        template_detail_kb(tpl, user.id),
        settings_menu_kb(user),
        help_kb(),
        timezone_picker_kb(onboarding=True),
        timezone_picker_kb(onboarding=False),
        digest_hours_kb(23),
        retro_kb(max_id, has_answer=True),
    ]

    for markup in markups:
        assert markup is not None
        for row in markup.inline_keyboard:
            for btn in row:
                if btn.callback_data is not None:
                    byte_len = len(btn.callback_data.encode("utf-8"))
                    assert byte_len <= 64, f"callback_data exceeds 64 bytes ({byte_len}): {btn.callback_data}"


async def test_safe_edit_text_ignores_message_not_modified() -> None:
    msg = AsyncMock()
    msg.message_id = 42
    msg.chat = SimpleNamespace(id=100)
    msg.edit_text = AsyncMock(
        side_effect=TelegramBadRequest(
            method=EditMessageText(text="x"),
            message="Bad Request: message is not modified",
        )
    )
    await safe_edit_text(msg, "same text")
    msg.answer.assert_not_awaited()


async def test_fsm_resets_when_reply_menu_or_start_pressed(
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """End-to-end Dispatcher test: Reply menu buttons & /start always clear active FSM state."""
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)
    dp.update.outer_middleware(DbSessionMiddleware(test_session_maker))
    dp.update.outer_middleware(UserMiddleware())
    register_handlers(dp)

    bot = Bot(token="123456:ABCDEF_FAKE_TOKEN_FOR_TEST_ONLY")
    sent_texts: list[str] = []

    async def fake_make_request(_self, _bot, method, timeout=None):
        if hasattr(method, "text"):
            sent_texts.append(method.text)
        return SimpleNamespace(message_id=1, id=999, username="CipherTestBot")

    bot.session.make_request = fake_make_request.__get__(bot.session, type(bot.session))  # type: ignore[method-assign]

    chat_id = 6001
    user_id = 6001
    key = StorageKey(bot_id=bot.id, chat_id=chat_id, user_id=user_id)
    fsm = FSMContext(storage=storage, key=key)

    try:
        for idx, (initial_state, button_text) in enumerate(
            [
                (TaskStates.waiting_for_text, BTN_SETTINGS),
                (ChallengeStates.waiting_for_title, BTN_TODAY),
                (FocusStates.waiting_for_custom_minutes, BTN_INBOX),
                (TaskStates.waiting_for_text, BTN_FOCUS),
                (ChallengeStates.waiting_for_invite_code, BTN_CHALLENGES),
                (TaskStates.waiting_for_text, "/start"),
            ],
            start=1,
        ):
            await fsm.set_state(initial_state)
            assert await fsm.get_state() == initial_state.state

            update = Update(
                update_id=idx,
                message=Message(
                    message_id=idx,
                    date=datetime.now(timezone.utc),
                    chat=Chat(id=chat_id, type="private"),
                    from_user=TgUser(
                        id=user_id,
                        is_bot=False,
                        first_name="Tester",
                        username=None,
                    ),
                    text=button_text,
                ),
            )
            await dp.feed_update(bot, update)
            assert await fsm.get_state() is None, (
                f"FSM state {initial_state} was NOT cleared by {button_text!r}"
            )
            assert len(sent_texts) >= idx

        async with test_session_maker() as session:
            creator, _ = await UserRepository(session).get_or_create(
                user_id=6099, username="host", full_name="Host"
            )
            ch = await create_challenge(
                session,
                creator=creator,
                title="Диплинк Дуэль",
                challenge_type="duel",
                goal_type="days",
                target_value=7,
                duration_days=7,
            )
            invite = ch.invite_code
            ch_id = ch.id

        new_uid = 6055
        deep_update = Update(
            update_id=99,
            message=Message(
                message_id=99,
                date=datetime.now(timezone.utc),
                chat=Chat(id=new_uid, type="private"),
                from_user=TgUser(
                    id=new_uid,
                    is_bot=False,
                    first_name="NewFriend",
                    username=None,
                ),
                text=f"/start ch_{invite}",
            ),
        )
        await dp.feed_update(bot, deep_update)

        async with test_session_maker() as verify_session:
            new_user = await UserRepository(verify_session).get_by_id(new_uid)
            assert new_user is not None
            from app.db.repositories.challenges import ChallengeRepository

            member = await ChallengeRepository(verify_session).get_member(ch_id, new_uid)
            assert member is not None

        bad_cases = [
            (FocusStates.waiting_for_custom_minutes, "-10"),
            (FocusStates.waiting_for_custom_minutes, "0"),
            (FocusStates.waiting_for_custom_minutes, "²"),
            (ChallengeStates.waiting_for_duration, "-7"),
            (ChallengeStates.waiting_for_target, "0"),
        ]
        for offset, (st, bad_text) in enumerate(bad_cases, start=200):
            await fsm.set_state(st)
            upd = Update(
                update_id=offset,
                message=Message(
                    message_id=offset,
                    date=datetime.now(timezone.utc),
                    chat=Chat(id=chat_id, type="private"),
                    from_user=TgUser(
                        id=user_id,
                        is_bot=False,
                        first_name="Tester",
                        username=None,
                    ),
                    text=bad_text,
                ),
            )
            await dp.feed_update(bot, upd)
            assert await fsm.get_state() == st.state, f"State should remain active on invalid input {bad_text!r}"
    finally:
        for r in list(dp.sub_routers):
            r._parent_router = None
        await bot.session.close()
