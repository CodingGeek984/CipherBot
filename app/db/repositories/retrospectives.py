"""Repository for Retrospective persistence."""

from __future__ import annotations

from datetime import date

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Retrospective


class RetrospectiveRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, retro_id: int, user_id: int) -> Retrospective | None:
        stmt = select(Retrospective).where(
            Retrospective.id == retro_id,
            Retrospective.user_id == user_id,
        )
        return await self.session.scalar(stmt)

    async def get_by_user_and_week(
        self, user_id: int, week_start: date
    ) -> Retrospective | None:
        stmt = (
            select(Retrospective)
            .where(
                Retrospective.user_id == user_id,
                Retrospective.week_start == week_start,
            )
            .order_by(Retrospective.created_at.desc())
            .limit(1)
        )
        return await self.session.scalar(stmt)

    async def upsert_for_week(
        self,
        *,
        user_id: int,
        week_start: date,
        tasks_closed: int,
        habit_checkins: int = 0,
    ) -> tuple[Retrospective, bool]:
        """Return (retrospective, created_now). Concurrency-safe against uq_retro_user_week."""
        existing = await self.get_by_user_and_week(user_id, week_start)
        if existing is not None:
            existing.tasks_closed = tasks_closed
            existing.habit_checkins = habit_checkins
            await self.session.commit()
            await self.session.refresh(existing)
            return existing, False

        retro = Retrospective(
            user_id=user_id,
            week_start=week_start,
            tasks_closed=tasks_closed,
            habit_checkins=habit_checkins,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(retro)
                await self.session.flush()
            await self.session.commit()
            await self.session.refresh(retro)
            return retro, True
        except IntegrityError:
            existing = await self.get_by_user_and_week(user_id, week_start)
            if existing is None:
                raise
            existing.tasks_closed = tasks_closed
            existing.habit_checkins = habit_checkins
            await self.session.commit()
            await self.session.refresh(existing)
            return existing, False

    async def save_reflection(
        self, retro_id: int, user_id: int, answer: str
    ) -> Retrospective | None:
        retro = await self.get_by_id(retro_id, user_id)
        if retro is None:
            return None
        retro.reflection_answer = answer.strip()
        await self.session.commit()
        await self.session.refresh(retro)
        return retro

    async def list_recent(self, user_id: int, limit: int = 5) -> list[Retrospective]:
        stmt = (
            select(Retrospective)
            .where(Retrospective.user_id == user_id)
            .order_by(Retrospective.week_start.desc())
            .limit(limit)
        )
        result = await self.session.scalars(stmt)
        return list(result.all())
