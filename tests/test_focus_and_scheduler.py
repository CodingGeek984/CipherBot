"""Tests for focus timers, recovery after restart, deleted linked tasks, and scheduler jobs."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock, patch

from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.methods import SendMessage
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers.focus import cb_focus_complete_linked_task
from app.bot.keyboards.callbacks import FocusCb
from app.db.models import FocusSession, FocusSessionStatus
from app.db.repositories.challenges import ChallengeRepository
from app.db.repositories.focus import FocusRepository
from app.db.repositories.retrospectives import RetrospectiveRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.users import UserRepository
from app.scheduler import jobs as scheduler_jobs
from app.services.telegram import safe_send_message


async def test_focus_recovery_completes_expired_and_reschedules_future(
    test_session_maker: async_sessionmaker[AsyncSession],
    mock_bot: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_jobs, "async_session_maker", test_session_maker)

    now = datetime.now(timezone.utc)
    async with test_session_maker() as session:
        user, _ = await UserRepository(session).get_or_create(
            user_id=3001, username="focus_user", full_name="Focus User"
        )
        task = await TaskRepository(session).create(user.id, "Рефакторинг")

        expired = FocusSession(
            user_id=user.id,
            duration_minutes=25,
            started_at=now - timedelta(minutes=30),
            ends_at=now - timedelta(minutes=5),
            status=FocusSessionStatus.ACTIVE.value,
            linked_task_id=task.id,
        )
        future = FocusSession(
            user_id=user.id,
            duration_minutes=50,
            started_at=now,
            ends_at=now + timedelta(minutes=50),
            status=FocusSessionStatus.ACTIVE.value,
        )
        session.add_all([expired, future])
        await session.commit()
        expired_id, future_id = expired.id, future.id

    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.start()
    try:
        await scheduler_jobs.restore_active_focus_sessions(scheduler, mock_bot)

        async with test_session_maker() as verify_session:
            fs_exp = await FocusRepository(verify_session).get_by_id(expired_id)
            fs_fut = await FocusRepository(verify_session).get_by_id(future_id)
            assert fs_exp is not None and fs_exp.status == FocusSessionStatus.COMPLETED.value
            assert fs_fut is not None and fs_fut.status == FocusSessionStatus.ACTIVE.value

        mock_bot.send_message.assert_awaited_once()
        job = scheduler.get_job(scheduler_jobs.focus_job_id(future_id))
        assert job is not None

        scheduler_jobs.cancel_focus_job(scheduler, future_id)
        assert scheduler.get_job(scheduler_jobs.focus_job_id(future_id)) is None
        scheduler_jobs.cancel_focus_job(scheduler, future_id)
    finally:
        scheduler.shutdown(wait=False)


async def test_focus_completion_when_linked_task_was_deleted_before_end(
    test_session_maker: async_sessionmaker[AsyncSession],
    mock_bot: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_jobs, "async_session_maker", test_session_maker)

    async with test_session_maker() as session:
        user, _ = await UserRepository(session).get_or_create(
            user_id=3002, username="del_task_user", full_name="Del Task"
        )
        task = await TaskRepository(session).create(user.id, "Временная задача")
        fs = await FocusRepository(session).create(
            user_id=user.id, duration_minutes=25, linked_task_id=task.id
        )
        fs_id, deleted_task_id = fs.id, task.id
        await TaskRepository(session).delete(task.id, user.id)

    await scheduler_jobs.complete_focus_session(mock_bot, fs_id)
    mock_bot.send_message.assert_awaited_once()
    call_kwargs = mock_bot.send_message.await_args.kwargs
    assert call_kwargs["reply_markup"] is None

    async with test_session_maker() as session:
        user = await UserRepository(session).get_by_id(3002)
        assert user is not None
        cb = AsyncMock()
        cb.message = None
        await cb_focus_complete_linked_task(
            cb, FocusCb(action="complete_task", value=deleted_task_id), session, user
        )
        cb.answer.assert_awaited_once()


async def test_safe_send_message_handles_forbidden_bad_request_and_retry_after() -> None:
    method = SendMessage(chat_id=1, text="hi")

    bot_forbidden = AsyncMock()
    bot_forbidden.send_message = AsyncMock(
        side_effect=TelegramForbiddenError(method=method, message="blocked")
    )
    assert await safe_send_message(bot_forbidden, 1, "hello") is False

    bot_bad = AsyncMock()
    bot_bad.send_message = AsyncMock(
        side_effect=TelegramBadRequest(method=method, message="chat not found")
    )
    assert await safe_send_message(bot_bad, 1, "hello") is False

    bot_retry = AsyncMock()
    bot_retry.send_message = AsyncMock(
        side_effect=[
            TelegramRetryAfter(method=method, message="flood", retry_after=0),
            MagicMock(),
        ]
    )
    with patch("app.services.telegram.asyncio.sleep", new=AsyncMock()) as mock_sleep:
        assert await safe_send_message(bot_retry, 1, "hello") is True
        mock_sleep.assert_awaited_once()


async def test_hourly_digest_and_weekly_retro_jobs(
    test_session_maker: async_sessionmaker[AsyncSession],
    mock_bot: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_jobs, "async_session_maker", test_session_maker)

    async with test_session_maker() as session:
        user, _ = await UserRepository(session).get_or_create(
            user_id=3003,
            username="digest_user",
            full_name="Digest User",
            default_timezone="Europe/Moscow",
            default_digest_hour=20,
        )
        await TaskRepository(session).create(user.id, "Подготовить отчёт")

    sunday_20_msk_in_utc = datetime(2026, 12, 13, 17, 0, tzinfo=timezone.utc)
    with patch("app.services.timezone.now_utc", return_value=sunday_20_msk_in_utc):
        await scheduler_jobs.run_hourly_digest_job(mock_bot)
        assert mock_bot.send_message.await_count == 1
        digest_text = mock_bot.send_message.await_args_list[0].kwargs["text"]
        assert "привыч" not in digest_text.lower()

        await scheduler_jobs.run_weekly_retro_job(mock_bot)
        assert mock_bot.send_message.await_count == 2
        retro_text = mock_bot.send_message.await_args_list[1].kwargs["text"]
        assert "привыч" not in retro_text.lower()

        await scheduler_jobs.run_weekly_retro_job(mock_bot)
        assert mock_bot.send_message.await_count == 2

    async with test_session_maker() as verify_session:
        retro = await RetrospectiveRepository(verify_session).get_by_user_and_week(
            3003, date(2026, 12, 7)
        )
        assert retro is not None


async def test_challenge_expiration_job_finishes_expired_challenges(
    test_session_maker: async_sessionmaker[AsyncSession],
    mock_bot: AsyncMock,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(scheduler_jobs, "async_session_maker", test_session_maker)

    async with test_session_maker() as session:
        user, _ = await UserRepository(session).get_or_create(
            user_id=3004, username="ch_exp", full_name="Ch Exp"
        )
        ch = await ChallengeRepository(session).create(
            creator_id=user.id,
            title="Прошлая дуэль",
            challenge_type="duel",
            goal_type="days",
            target_value=3,
            duration_days=3,
            invite_code="exp12345",
            start_date=date(2026, 12, 1),
            end_date=date(2026, 12, 3),
        )
        ch_id = ch.id

    await scheduler_jobs.run_challenge_expiration_job(mock_bot)
    async with test_session_maker() as verify_session:
        loaded = await ChallengeRepository(verify_session).get_by_id(ch_id)
        assert loaded is not None and loaded.status == "finished"
    mock_bot.send_message.assert_awaited_once()
