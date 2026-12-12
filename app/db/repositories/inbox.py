"""Repository for InboxItem persistence."""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import InboxItem, Task


class InboxRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, item_id: int, user_id: int) -> InboxItem | None:
        stmt = select(InboxItem).where(
            InboxItem.id == item_id, InboxItem.user_id == user_id
        )
        return await self.session.scalar(stmt)

    async def list_for_user(self, user_id: int, limit: int = 30) -> list[InboxItem]:
        stmt = (
            select(InboxItem)
            .where(InboxItem.user_id == user_id)
            .order_by(InboxItem.created_at.desc())
            .limit(limit)
        )
        result = await self.session.scalars(stmt)
        return list(result.all())

    async def create(self, user_id: int, text: str) -> InboxItem:
        clean_text = text.strip()
        if not clean_text:
            raise ValueError("Inbox text must not be empty")
        item = InboxItem(user_id=user_id, text=clean_text)
        self.session.add(item)
        await self.session.commit()
        await self.session.refresh(item)
        return item

    async def move_to_task(self, item_id: int, user_id: int) -> Task | None:
        """Atomically move an inbox item into tasks (race-safe under concurrent clicks)."""
        item = await self.get_by_id(item_id, user_id)
        if item is None:
            return None
        item_text = item.text

        del_result = await self.session.execute(
            delete(InboxItem).where(
                InboxItem.id == item_id, InboxItem.user_id == user_id
            )
        )
        if not del_result.rowcount:
            return None

        task = Task(user_id=user_id, text=item_text, is_done=False)
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)
        return task

    async def delete(self, item_id: int, user_id: int) -> bool:
        result = await self.session.execute(
            delete(InboxItem).where(
                InboxItem.id == item_id, InboxItem.user_id == user_id
            )
        )
        await self.session.commit()
        return bool(result.rowcount)
