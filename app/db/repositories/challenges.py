"""Repository for Challenge and ChallengeMember persistence."""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.db.models import Challenge, ChallengeMember, ChallengeStatus


class ChallengeRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, challenge_id: int) -> Challenge | None:
        stmt = (
            select(Challenge)
            .options(
                selectinload(Challenge.members).selectinload(ChallengeMember.user),
                selectinload(Challenge.creator),
            )
            .where(Challenge.id == challenge_id)
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(stmt)

    async def get_by_invite_code(self, invite_code: str) -> Challenge | None:
        stmt = (
            select(Challenge)
            .options(
                selectinload(Challenge.members).selectinload(ChallengeMember.user),
                selectinload(Challenge.creator),
            )
            .where(func.lower(Challenge.invite_code) == invite_code.strip().lower())
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(stmt)

    async def list_for_user(
        self, user_id: int, *, active_only: bool = True
    ) -> list[Challenge]:
        stmt = (
            select(Challenge)
            .join(ChallengeMember, ChallengeMember.challenge_id == Challenge.id)
            .options(
                selectinload(Challenge.members).selectinload(ChallengeMember.user)
            )
            .where(ChallengeMember.user_id == user_id)
        )
        if active_only:
            stmt = stmt.where(Challenge.status == ChallengeStatus.ACTIVE.value)
        stmt = stmt.order_by(Challenge.end_date.asc(), Challenge.id.desc())
        result = await self.session.scalars(stmt)
        return list(result.unique().all())

    async def list_expired_active(self, cutoff_date: date) -> list[Challenge]:
        stmt = (
            select(Challenge)
            .options(
                selectinload(Challenge.members).selectinload(ChallengeMember.user)
            )
            .where(
                Challenge.status == ChallengeStatus.ACTIVE.value,
                Challenge.end_date < cutoff_date,
            )
        )
        result = await self.session.scalars(stmt)
        return list(result.unique().all())

    async def create(
        self,
        *,
        creator_id: int,
        title: str,
        challenge_type: str,
        goal_type: str,
        target_value: int,
        duration_days: int,
        invite_code: str,
        start_date: date,
        end_date: date,
    ) -> Challenge:
        challenge = Challenge(
            creator_id=creator_id,
            title=title.strip(),
            type=challenge_type,
            goal_type=goal_type,
            target_value=target_value,
            duration_days=duration_days,
            invite_code=invite_code,
            status=ChallengeStatus.ACTIVE.value,
            start_date=start_date,
            end_date=end_date,
        )
        self.session.add(challenge)
        await self.session.flush()

        creator_member = ChallengeMember(
            challenge_id=challenge.id,
            user_id=creator_id,
            progress=0,
        )
        self.session.add(creator_member)
        await self.session.commit()

        loaded = await self.get_by_id(challenge.id)
        assert loaded is not None
        return loaded

    async def add_member(
        self, challenge_id: int, user_id: int
    ) -> tuple[ChallengeMember | None, bool]:
        """Add member idempotently using a SAVEPOINT. Returns (member, joined_now)."""
        existing = await self.get_member(challenge_id, user_id)
        if existing is not None:
            return existing, False

        member = ChallengeMember(
            challenge_id=challenge_id,
            user_id=user_id,
            progress=0,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(member)
                await self.session.flush()
            await self.session.commit()
            await self.session.refresh(member)
            return member, True
        except IntegrityError:
            existing = await self.get_member(challenge_id, user_id)
            return existing, False

    async def get_member(
        self, challenge_id: int, user_id: int
    ) -> ChallengeMember | None:
        stmt = (
            select(ChallengeMember)
            .options(selectinload(ChallengeMember.user))
            .where(
                ChallengeMember.challenge_id == challenge_id,
                ChallengeMember.user_id == user_id,
            )
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(stmt)

    async def get_member_by_id(self, member_id: int) -> ChallengeMember | None:
        stmt = (
            select(ChallengeMember)
            .options(selectinload(ChallengeMember.user))
            .where(ChallengeMember.id == member_id)
            .execution_options(populate_existing=True)
        )
        return await self.session.scalar(stmt)

    async def update_member_checkin(
        self,
        member: ChallengeMember,
        checkin_date: date,
        increment: int = 1,
        *,
        once_per_day: bool = False,
    ) -> tuple[ChallengeMember, bool]:
        """Atomically increment member progress. Returns (member, updated)."""
        stmt = update(ChallengeMember).where(ChallengeMember.id == member.id)
        if once_per_day:
            stmt = stmt.where(
                or_(
                    ChallengeMember.last_checkin_date.is_(None),
                    ChallengeMember.last_checkin_date != checkin_date,
                )
            )
        stmt = stmt.values(
            progress=ChallengeMember.progress + increment,
            last_checkin_date=checkin_date,
        )
        result = await self.session.execute(stmt)
        if not result.rowcount:
            refreshed = await self.get_member_by_id(member.id)
            return (refreshed or member), False

        await self.session.commit()
        refreshed = await self.get_member_by_id(member.id)
        return (refreshed or member), True

    async def update_member_supported_at(
        self, member: ChallengeMember, supported_at: datetime
    ) -> ChallengeMember:
        member.last_supported_at = supported_at
        await self.session.commit()
        await self.session.refresh(member)
        return member

    async def mark_finished(self, challenge: Challenge) -> Challenge:
        challenge.status = ChallengeStatus.FINISHED.value
        await self.session.commit()
        await self.session.refresh(challenge)
        return challenge
