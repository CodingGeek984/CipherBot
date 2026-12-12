"""Repository for User persistence."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import User


class UserRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, user_id: int) -> User | None:
        return await self.session.get(User, user_id)

    async def get_or_create(
        self,
        *,
        user_id: int,
        username: str | None,
        full_name: str | None,
        default_timezone: str = "UTC",
        default_digest_hour: int | None = 9,
    ) -> tuple[User, bool]:
        """Return (user, created). Concurrency-safe via SAVEPOINT."""
        clean_name = (full_name or "").strip() or (
            f"@{username}" if username else f"User {user_id}"
        )
        user = await self.get_by_id(user_id)
        if user is not None:
            changed = False
            if user.username != username:
                user.username = username
                changed = True
            if clean_name and user.full_name != clean_name:
                user.full_name = clean_name
                changed = True
            if changed:
                await self.session.commit()
            return user, False

        user = User(
            id=user_id,
            username=username,
            full_name=clean_name,
            timezone=default_timezone,
            digest_hour=default_digest_hour,
        )
        try:
            async with self.session.begin_nested():
                self.session.add(user)
                await self.session.flush()
            await self.session.commit()
            await self.session.refresh(user)
            return user, True
        except IntegrityError:
            existing = await self.get_by_id(user_id)
            if existing is None:
                raise
            return existing, False

    async def update_timezone(self, user_id: int, timezone: str) -> User | None:
        user = await self.get_by_id(user_id)
        if user is None:
            return None
        user.timezone = timezone
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def update_digest_hour(self, user_id: int, digest_hour: int | None) -> User | None:
        user = await self.get_by_id(user_id)
        if user is None:
            return None
        user.digest_hour = digest_hour
        await self.session.commit()
        await self.session.refresh(user)
        return user

    async def list_all(self) -> list[User]:
        result = await self.session.scalars(select(User))
        return list(result.all())

    async def list_with_digest_enabled(self) -> list[User]:
        result = await self.session.scalars(
            select(User).where(User.digest_hour.is_not(None))
        )
        return list(result.all())
