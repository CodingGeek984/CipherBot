"""Concurrency stress tests, anti-flood throttling, global error handler, secret redaction, pagination & power commands."""

from __future__ import annotations

import asyncio
from datetime import datetime, timezone
import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock

from aiogram import Bot, Dispatcher, Router
from aiogram.filters import Command
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User as TgUser
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import errors as errors_module
from app.bot.handlers import register_handlers
from app.bot.handlers.challenges import _build_challenges_list
from app.bot.handlers.inbox import build_inbox_view
from app.bot.handlers.tasks import build_tasks_view
from app.bot.middlewares import DbSessionMiddleware, ThrottlingMiddleware, UserMiddleware
from app.db.models import ChallengeGoalType, ChallengeType
from app.db.repositories.challenges import ChallengeRepository
from app.db.repositories.focus import FocusRepository
from app.db.repositories.inbox import InboxRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.users import UserRepository
from app.logging_config import SecretRedactingFilter, UserContextFilter, current_user_id
from app.services.challenges import checkin_challenge, create_challenge


async def test_concurrent_challenge_daily_checkins_increment_once(
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """5 parallel daily challenge check-ins must increment progress only once."""
    async with test_session_maker() as s:
        user, _ = await UserRepository(s).get_or_create(
            user_id=8002, username="race_ch", full_name="Race Ch"
        )
        ch = await create_challenge(
            s,
            creator=user,
            title="Атомарная дуэль",
            challenge_type=ChallengeType.DUEL.value,
            goal_type=ChallengeGoalType.DAYS.value,
            target_value=7,
            duration_days=7,
        )
        ch_id = ch.id

    async def _worker() -> bool:
        async with test_session_maker() as ws:
            u = await UserRepository(ws).get_by_id(8002)
            assert u is not None
            res = await checkin_challenge(ws, challenge_id=ch_id, user=u)
            return bool(res and res.changed)

    results = await asyncio.gather(*[_worker() for _ in range(5)])
    assert sum(1 for r in results if r) == 1

    async with test_session_maker() as verify_s:
        member = await ChallengeRepository(verify_s).get_member(ch_id, 8002)
        assert member is not None and member.progress == 1


async def test_concurrent_inbox_move_to_task_creates_single_task(
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """5 parallel '➡️ В задачи' clicks on the same inbox note must create exactly 1 task."""
    async with test_session_maker() as s:
        user, _ = await UserRepository(s).get_or_create(
            user_id=8003, username="race_ib", full_name="Race Inbox"
        )
        note = await InboxRepository(s).create(user.id, "Уникальная идея")
        note_id = note.id

    async def _worker() -> bool:
        async with test_session_maker() as ws:
            moved = await InboxRepository(ws).move_to_task(note_id, 8003)
            return moved is not None

    results = await asyncio.gather(*[_worker() for _ in range(5)])
    assert sum(1 for r in results if r) == 1

    async with test_session_maker() as verify_s:
        tasks = await TaskRepository(verify_s).list_for_user(8003)
        notes = await InboxRepository(verify_s).list_for_user(8003)
        assert len(tasks) == 1
        assert len(notes) == 0


async def test_throttling_middleware_blocks_rapid_spam_and_recovers() -> None:
    mw = ThrottlingMiddleware(message_interval=0.2, callback_interval=0.2)
    called = 0

    async def handler(_event, _data):
        nonlocal called
        called += 1
        return "ok"

    tg_user = TgUser(id=8010, is_bot=False, first_name="Spammer")
    cb = AsyncMock(spec=CallbackQuery)
    cb.answer = AsyncMock()
    assert await mw(handler, cb, {"event_from_user": tg_user}) == "ok"
    assert called == 1

    assert await mw(handler, cb, {"event_from_user": tg_user}) is None
    assert called == 1
    cb.answer.assert_awaited_once()

    await asyncio.sleep(0.22)
    assert await mw(handler, cb, {"event_from_user": tg_user}) == "ok"
    assert called == 2


async def test_global_error_handler_catches_exception_and_notifies_user() -> None:
    dp = Dispatcher(storage=MemoryStorage())
    boom_router = Router(name="boom")

    @boom_router.message(Command("boom"))
    async def cmd_boom(_message: Message) -> None:
        raise RuntimeError("Simulated crash")

    dp.include_routers(errors_module.router, boom_router)

    bot = Bot(token="123456:ABCDEF_ERROR_TEST_TOKEN")
    sent: list[str] = []

    async def _fake_request(_self, _bot, method, timeout=None):
        if hasattr(method, "text"):
            sent.append(str(method.text))
        return SimpleNamespace(message_id=1)

    bot.session.make_request = _fake_request.__get__(  # type: ignore[method-assign]
        bot.session, type(bot.session)
    )
    try:
        upd = Update(
            update_id=1,
            message=Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=8020, type="private"),
                from_user=TgUser(id=8020, is_bot=False, first_name="Victim"),
                text="/boom",
            ),
        )
        await dp.feed_update(bot, upd)
        assert any("пошло не так" in txt for txt in sent)
    finally:
        errors_module.router._parent_router = None
        boom_router._parent_router = None
        await bot.session.close()


def test_secret_redacting_and_user_context_log_filters() -> None:
    secret_filter = SecretRedactingFilter(
        secrets=["SuperSecretPwd99", "987654321:AAH_real_secret_token_value"]
    )
    user_filter = UserContextFilter()

    token = current_user_id.set(424242)
    try:
        rec = logging.LogRecord(
            name="test",
            level=logging.ERROR,
            pathname=__file__,
            lineno=1,
            msg="Failed connecting postgresql+asyncpg://postgres:SuperSecretPwd99@localhost/PacerBot token=%s",
            args=("987654321:AAH_real_secret_token_value",),
            exc_info=None,
        )
        assert user_filter.filter(rec) is True
        assert secret_filter.filter(rec) is True
        formatted = rec.getMessage()
        assert rec.user_id == "424242"  # type: ignore[attr-defined]
        assert "SuperSecretPwd99" not in formatted
        assert "AAH_real_secret_token_value" not in formatted
        assert "***REDACTED***" in formatted
    finally:
        current_user_id.reset(token)


async def test_pagination_across_tasks_inbox_and_challenges(
    db_session: AsyncSession,
) -> None:
    user, _ = await UserRepository(db_session).get_or_create(
        user_id=8030, username="pager", full_name="Pager"
    )
    task_repo = TaskRepository(db_session)
    inbox_repo = InboxRepository(db_session)

    await task_repo.create_many(user.id, [f"Задача #{i}" for i in range(1, 21)])
    for i in range(1, 21):
        await inbox_repo.create(user.id, f"Заметка #{i}")
    for i in range(1, 13):
        await create_challenge(
            db_session,
            creator=user,
            title=f"Челлендж #{i}",
            challenge_type="duel",
            goal_type="days",
            target_value=7,
            duration_days=7,
        )

    t_text_p1, t_kb_p1 = await build_tasks_view(db_session, user, page=1)
    t_text_p2, t_kb_p2 = await build_tasks_view(db_session, user, page=2)
    t_text_p99, _ = await build_tasks_view(db_session, user, page=99)
    assert "стр. 1/3" in t_text_p1
    assert "стр. 2/3" in t_text_p2
    assert "стр. 3/3" in t_text_p99
    p2_labels = [b.text for row in t_kb_p2.inline_keyboard for b in row]
    assert "◀️" in p2_labels and "2/3" in p2_labels and "▶️" in p2_labels

    i_text, i_kb = await build_inbox_view(db_session, user, page=2)
    assert "стр. 2/3" in i_text
    i_labels = [b.text for row in i_kb.inline_keyboard for b in row]
    assert "◀️" in i_labels and "2/3" in i_labels and "▶️" in i_labels

    c_text, c_kb = await _build_challenges_list(db_session, user, active_only=True, page=1)
    assert "стр. 1/2" in c_text
    c_labels = [b.text for row in c_kb.inline_keyboard for b in row]
    assert "1/2" in c_labels and "▶️" in c_labels

    for kb in (t_kb_p1, t_kb_p2, i_kb, c_kb):
        for row in kb.inline_keyboard:
            for btn in row:
                if btn.callback_data:
                    assert len(btn.callback_data.encode("utf-8")) <= 64


async def test_power_commands_and_adversarial_long_emoji_inputs(
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    storage = MemoryStorage()
    dp = Dispatcher(storage=storage)
    dp.update.outer_middleware(DbSessionMiddleware(test_session_maker))
    dp.update.outer_middleware(UserMiddleware())
    register_handlers(dp)
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.start()
    dp["scheduler"] = scheduler

    bot = Bot(token="123456:ABCDEF_POWER_TEST_TOKEN")
    sent: list[str] = []

    async def _fake_request(_self, _bot, method, timeout=None):
        if hasattr(method, "text"):
            sent.append(str(method.text))
        return SimpleNamespace(message_id=1)

    bot.session.make_request = _fake_request.__get__(  # type: ignore[method-assign]
        bot.session, type(bot.session)
    )

    uid = 8040
    seq = 1

    async def _send(text: str) -> None:
        nonlocal seq
        upd = Update(
            update_id=seq,
            message=Message(
                message_id=seq,
                date=datetime.now(timezone.utc),
                chat=Chat(id=uid, type="private"),
                from_user=TgUser(id=uid, is_bot=False, first_name="Power🔥", username=None),
                text=text,
            ),
        )
        seq += 1
        await dp.feed_update(bot, upd)

    try:
        await _send("/add " + ("A" * 5005))
        async with test_session_maker() as s:
            assert await TaskRepository(s).count_open(uid) == 0

        await _send("/add 🚀 <b>Релиз</b> & проверка 👨‍👩‍👧‍👦")
        async with test_session_maker() as s:
            assert await TaskRepository(s).count_open(uid) == 1

        await _send("/inbox " + ("Б" * 1200))
        await _send("/inbox 💡 <script>alert(1)</script> идея")
        async with test_session_maker() as s:
            notes = await InboxRepository(s).list_for_user(uid)
            assert len(notes) == 1

        await _send("/focus -5")
        await _send("/focus 999")
        async with test_session_maker() as s:
            assert await FocusRepository(s).get_active_for_user(uid) is None

        await _send("/focus 30")
        async with test_session_maker() as s:
            active = await FocusRepository(s).get_active_for_user(uid)
            assert active is not None and active.duration_minutes == 30

        # Fallback handler responds politely on unknown text and unknown /cmd (never silent)
        before_fb = len(sent)
        await _send("просто произвольный текст")
        await _send("/unknown_command")
        assert len(sent) >= before_fb + 2
        assert any("Не совсем понял" in txt for txt in sent[before_fb:])
        assert any("Неизвестная команда" in txt for txt in sent[before_fb:])
    finally:
        for r in list(dp.sub_routers):
            r._parent_router = None
        await bot.session.close()
        scheduler.shutdown(wait=False)


async def test_ipv4_session_and_cached_bot_username() -> None:
    import socket
    from app.main import IPv4AiohttpSession
    from app.services.telegram import _BOT_USERNAME_CACHE, get_bot_username

    session = IPv4AiohttpSession()
    assert session._connector_init["family"] == socket.AF_INET
    await session.close()

    bot = AsyncMock(spec=Bot)
    bot.id = 919191
    bot.get_me = AsyncMock(return_value=SimpleNamespace(username="CachedTestBot"))
    _BOT_USERNAME_CACHE.pop(bot.id, None)

    assert await get_bot_username(bot) == "CachedTestBot"
    assert await get_bot_username(bot) == "CachedTestBot"
    bot.get_me.assert_awaited_once()
    _BOT_USERNAME_CACHE.pop(bot.id, None)
