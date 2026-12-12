"""Database schema verification, repository CRUD, middleware rollback, and live PG check."""

from __future__ import annotations

from datetime import date
import pathlib

import pytest
from sqlalchemy import CheckConstraint, DateTime, Enum as SaEnum, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.middlewares.db import DbSessionMiddleware
from app.config import get_settings
from app.db.base import Base, async_engine
from app.db.models import (
    ChallengeGoalType,
    ChallengeType,
    FocusSessionStatus,
    TemplateCategory,
)
from app.db.repositories.challenges import ChallengeRepository
from app.db.repositories.focus import FocusRepository
from app.db.repositories.inbox import InboxRepository
from app.db.repositories.retrospectives import RetrospectiveRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.templates import TemplateRepository
from app.db.repositories.users import UserRepository
from app.db.seeder import ensure_system_templates


EXPECTED_TABLES = {
    "users",
    "tasks",
    "habits",
    "habit_logs",
    "inbox_items",
    "focus_sessions",
    "challenges",
    "challenge_members",
    "templates",
    "retrospectives",
}


def test_models_match_pacerbot_schema_strictly() -> None:
    assert set(Base.metadata.tables.keys()) == EXPECTED_TABLES

    # Status and type columns MUST be VARCHAR(16) with CHECK, never PostgreSQL ENUM
    varchar_checked_cols = [
        ("focus_sessions", "status"),
        ("challenges", "type"),
        ("challenges", "goal_type"),
        ("challenges", "status"),
        ("templates", "category"),
    ]
    for table_name, col_name in varchar_checked_cols:
        table = Base.metadata.tables[table_name]
        col = table.columns[col_name]
        assert isinstance(col.type, String) and col.type.length == 16
        assert not isinstance(col.type, SaEnum)
        checks = [c for c in table.constraints if isinstance(c, CheckConstraint)]
        assert any(col_name in str(c.sqltext) for c in checks)

    # All DateTime columns MUST have timezone=True (TIMESTAMPTZ)
    for table_name, table in Base.metadata.tables.items():
        for col in table.columns:
            if isinstance(col.type, DateTime):
                assert col.type.timezone is True, f"{table_name}.{col.name} must be TIMESTAMPTZ"

    # templates.payload MUST be JSONB
    assert isinstance(Base.metadata.tables["templates"].columns["payload"].type, JSONB)

    # challenge_members MUST have last_supported_at (TIMESTAMPTZ)
    cm_table = Base.metadata.tables["challenge_members"]
    assert "last_supported_at" in cm_table.columns
    assert isinstance(cm_table.columns["last_supported_at"].type, DateTime)
    assert cm_table.columns["last_supported_at"].type.timezone is True

    # Unique constraints on habit_logs, challenge_members, retrospectives
    hl_uqs = [
        tuple(c.columns.keys())
        for c in Base.metadata.tables["habit_logs"].constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ("habit_id", "log_date") in hl_uqs

    cm_uqs = [
        tuple(c.columns.keys())
        for c in cm_table.constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ("challenge_id", "user_id") in cm_uqs

    retro_uqs = [
        tuple(c.columns.keys())
        for c in Base.metadata.tables["retrospectives"].constraints
        if isinstance(c, UniqueConstraint)
    ]
    assert ("user_id", "week_start") in retro_uqs


def test_no_create_all_or_drop_all_in_app() -> None:
    for path in pathlib.Path("app").rglob("*.py"):
        content = path.read_text(encoding="utf-8")
        assert "create_all(" not in content, f"create_all found in {path}"
        assert "drop_all(" not in content, f"drop_all found in {path}"


async def test_live_postgres_pacerbot_connection_and_tables() -> None:
    """Verify real PostgreSQL PacerBot schema if a real password is configured in .env."""
    url = get_settings().database_url
    if "<PASSWORD>" in url:
        pytest.skip("DATABASE_URL still uses <PASSWORD> placeholder in .env")

    try:
        async with async_engine.connect() as conn:
            assert (await conn.execute(text("SELECT 1"))).scalar_one() == 1
            rows = await conn.execute(
                text(
                    "SELECT table_name FROM information_schema.tables "
                    "WHERE table_schema = 'public'"
                )
            )
            pg_tables = {row[0] for row in rows}
            assert EXPECTED_TABLES.issubset(pg_tables)
    except OSError as exc:
        pytest.skip(f"PostgreSQL socket not reachable in sandboxed environment: {exc}")
    finally:
        await async_engine.dispose()


async def test_repositories_full_crud_and_cascade(db_session: AsyncSession) -> None:
    user_repo = UserRepository(db_session)
    user, created = await user_repo.get_or_create(
        user_id=1001,
        username=None,
        full_name="   ",
        default_timezone="Europe/Moscow",
        default_digest_hour=9,
    )
    assert created is True
    assert user.username is None
    assert user.display_name == "User 1001"

    # Second call updates profile without duplicating
    user2, created2 = await user_repo.get_or_create(
        user_id=1001,
        username="danik_dev",
        full_name="Даник",
    )
    assert created2 is False
    assert user2.username == "danik_dev"
    assert user2.display_name == "Даник"

    # Tasks CRUD
    task_repo = TaskRepository(db_session)
    t1 = await task_repo.create(user.id, "Написать тесты")
    t2 = await task_repo.create(user.id, "Проверить миграции")
    assert await task_repo.count_open(user.id) == 2

    t1 = await task_repo.toggle_done(t1.id, user.id)
    assert t1 is not None and t1.is_done is True and t1.completed_at is not None
    assert await task_repo.count_open(user.id) == 1

    cleared = await task_repo.clear_completed(user.id)
    assert cleared == 1
    assert len(await task_repo.list_for_user(user.id)) == 1
    assert await task_repo.delete(t2.id, user.id) is True

    # Inbox atomic move_to_task
    inbox_repo = InboxRepository(db_session)
    note = await inbox_repo.create(user.id, "Идея для фичи")
    moved = await inbox_repo.move_to_task(note.id, user.id)
    assert moved is not None and moved.text == "Идея для фичи"
    assert await inbox_repo.get_by_id(note.id, user.id) is None
    assert await inbox_repo.move_to_task(note.id, user.id) is None  # idempotent

    # Focus CRUD
    focus_repo = FocusRepository(db_session)
    fs = await focus_repo.create(
        user_id=user.id, duration_minutes=25, linked_task_id=moved.id
    )
    assert fs.status == FocusSessionStatus.ACTIVE.value
    fs_done, changed = await focus_repo.set_status(fs.id, FocusSessionStatus.COMPLETED)
    assert changed is True and fs_done is not None and fs_done.status == "completed"
    _, changed_again = await focus_repo.set_status(fs.id, FocusSessionStatus.CANCELLED)
    assert changed_again is False

    # Challenges CRUD
    ch_repo = ChallengeRepository(db_session)
    ch = await ch_repo.create(
        creator_id=user.id,
        title="Тест",
        challenge_type=ChallengeType.DUEL.value,
        goal_type=ChallengeGoalType.DAYS.value,
        target_value=7,
        duration_days=7,
        invite_code="abcd1234",
        start_date=date(2026, 12, 9),
        end_date=date(2026, 12, 15),
    )
    found = await ch_repo.get_by_invite_code("ABCD1234")
    assert found is not None and found.id == ch.id

    # System seeder idempotency
    seeded_first = await ensure_system_templates(db_session)
    seeded_second = await ensure_system_templates(db_session)
    assert seeded_first >= 3
    assert seeded_second == 0

    tpl_repo = TemplateRepository(db_session)
    avail = await tpl_repo.list_available(user.id)
    assert len(avail) == seeded_first

    # Retro upsert idempotency (uq_retro_user_week)
    retro_repo = RetrospectiveRepository(db_session)
    r1, c1 = await retro_repo.upsert_for_week(
        user_id=user.id,
        week_start=date(2026, 12, 7),
        tasks_closed=5,
        habit_checkins=4,
    )
    r2, c2 = await retro_repo.upsert_for_week(
        user_id=user.id,
        week_start=date(2026, 12, 7),
        tasks_closed=8,
        habit_checkins=6,
    )
    assert c1 is True and c2 is False
    assert r1.id == r2.id
    assert r2.tasks_closed == 8 and r2.habit_checkins == 6


async def test_db_session_middleware_rolls_back_on_error(
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    mw = DbSessionMiddleware(test_session_maker)

    async def failing_handler(_event: object, data: dict[str, object]) -> None:
        session = data["session"]
        assert isinstance(session, AsyncSession)
        await UserRepository(session).get_or_create(
            user_id=7777, username="tmp", full_name="Tmp"
        )
        # Add uncommitted task then raise
        session.add(
            await _build_uncommitted_task(7777)
        )
        await session.flush()
        raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        await mw(failing_handler, object(), {})

    # Verify uncommitted task was rolled back
    async with test_session_maker() as verify_session:
        tasks = await TaskRepository(verify_session).list_for_user(7777)
        assert tasks == []


async def _build_uncommitted_task(user_id: int):
    from app.db.models import Task

    return Task(user_id=user_id, text="Must rollback", is_done=False)


async def test_repositories_reject_empty_text_and_non_positive_duration(
    db_session: AsyncSession,
) -> None:
    user, _ = await UserRepository(db_session).get_or_create(
        user_id=1099, username=None, full_name="Validator"
    )
    with pytest.raises(ValueError):
        await TaskRepository(db_session).create(user.id, "   ")
    with pytest.raises(ValueError):
        await InboxRepository(db_session).create(user.id, " \n\t ")
    with pytest.raises(ValueError):
        await FocusRepository(db_session).create(user_id=user.id, duration_minutes=0)
    with pytest.raises(ValueError):
        await FocusRepository(db_session).create(user_id=user.id, duration_minutes=-15)

