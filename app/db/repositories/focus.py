"""Repository for FocusSession persistence."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import FocusSession, FocusSessionStatus


class FocusRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, session_id: int) -> FocusSession | None:
        stmt = (
            select(FocusSession)
            .options(
                selectinload(FocusSession.linked_task),
                selectinload(FocusSession.user),
            )
            .where(FocusSession.id == session_id)
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(stmt)

    async def get_active_for_user(self, user_id: int) -> FocusSession | None:
        stmt = (
            select(FocusSession)
            .options(selectinload(FocusSession.linked_task))
            .where(
                FocusSession.user_id == user_id,
                FocusSession.status == FocusSessionStatus.ACTIVE.value,
            )
            .order_by(FocusSession.started_at.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def list_all_active(self) -> list[FocusSession]:
        stmt = (
            select(FocusSession)
            .options(
                selectinload(FocusSession.linked_task),
                selectinload(FocusSession.user),
            )
            .where(FocusSession.status == FocusSessionStatus.ACTIVE.value)
            .order_by(FocusSession.ends_at.asc())
        )
        result = await self.session.scalars(stmt)
        return list(result.all())

    async def create(
        self,
        *,
        user_id: int,
        duration_minutes: int,
        linked_task_id: int | None = None,
    ) -> FocusSession:
        if duration_minutes <= 0:
            raise ValueError("Focus duration_minutes must be positive")
        now = datetime.now(timezone.utc)
        ends_at = now + timedelta(minutes=duration_minutes)
        focus_session = FocusSession(
            user_id=user_id,
            duration_minutes=duration_minutes,
            started_at=now,
            ends_at=ends_at,
            status=FocusSessionStatus.ACTIVE.value,
            linked_task_id=linked_task_id,
        )
        self.session.add(focus_session)
        await self.session.commit()
        loaded = await self.get_by_id(focus_session.id)
        assert loaded is not None
        return loaded

    async def set_status(
        self,
        session_id: int,
        new_status: FocusSessionStatus,
        *,
        only_if_active: bool = True,
    ) -> tuple[FocusSession | None, bool]:
        """Update focus session status. Returns (session, changed)."""
        focus_session = await self.get_by_id(session_id)
        if focus_session is None:
            return None, False
        if only_if_active and focus_session.status != FocusSessionStatus.ACTIVE.value:
            return focus_session, False
        focus_session.status = new_status.value
        await self.session.commit()
        await self.session.refresh(focus_session)
        return focus_session, True
