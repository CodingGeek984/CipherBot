"""Repository for Task persistence."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Task


class TaskRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, task_id: int, user_id: int) -> Task | None:
        stmt = select(Task).where(Task.id == task_id, Task.user_id == user_id)
        return await self.session.scalar(stmt)

    async def list_for_user(
        self,
        user_id: int,
        *,
        only_open: bool = False,
        limit: int = 50,
    ) -> list[Task]:
        stmt = select(Task).where(Task.user_id == user_id)
        if only_open:
            stmt = stmt.where(Task.is_done.is_(False))
        stmt = stmt.order_by(Task.is_done.asc(), Task.created_at.desc()).limit(limit)
        result = await self.session.scalars(stmt)
        return list(result.all())

    async def count_open(self, user_id: int) -> int:
        count = await self.session.scalar(
            select(func.count(Task.id)).where(
                Task.user_id == user_id, Task.is_done.is_(False)
            )
        )
        return int(count or 0)

    async def create(self, user_id: int, text: str) -> Task:
        clean_text = text.strip()
        if not clean_text:
            raise ValueError("Task text must not be empty")
        task = Task(user_id=user_id, text=clean_text, is_done=False)
        self.session.add(task)
        await self.session.commit()
        await self.session.refresh(task)
        return task

    async def create_many(self, user_id: int, texts: list[str]) -> list[Task]:
        tasks = [
            Task(user_id=user_id, text=item.strip(), is_done=False)
            for item in texts
            if item.strip()
        ]
        if not tasks:
            return []
        self.session.add_all(tasks)
        await self.session.commit()
        for task in tasks:
            await self.session.refresh(task)
        return tasks

    async def toggle_done(self, task_id: int, user_id: int) -> Task | None:
        task = await self.get_by_id(task_id, user_id)
        if task is None:
            return None
        task.is_done = not task.is_done
        task.completed_at = datetime.now(timezone.utc) if task.is_done else None
        await self.session.commit()
        await self.session.refresh(task)
        return task

    async def mark_done(self, task_id: int, user_id: int) -> tuple[Task | None, bool]:
        """Mark task done idempotently. Returns (task, changed)."""
        task = await self.get_by_id(task_id, user_id)
        if task is None:
            return None, False
        if task.is_done:
            return task, False
        task.is_done = True
        task.completed_at = datetime.now(timezone.utc)
        await self.session.commit()
        await self.session.refresh(task)
        return task, True

    async def delete(self, task_id: int, user_id: int) -> bool:
        result = await self.session.execute(
            delete(Task).where(Task.id == task_id, Task.user_id == user_id)
        )
        await self.session.commit()
        return bool(result.rowcount)

    async def clear_completed(self, user_id: int) -> int:
        result = await self.session.execute(
            delete(Task).where(Task.user_id == user_id, Task.is_done.is_(True))
        )
        await self.session.commit()
        return int(result.rowcount or 0)

    async def count_completed_between(
        self, user_id: int, start_utc: datetime, end_utc: datetime
    ) -> int:
        count = await self.session.scalar(
            select(func.count(Task.id)).where(
                Task.user_id == user_id,
                Task.is_done.is_(True),
                Task.completed_at.is_not(None),
                Task.completed_at >= start_utc,
                Task.completed_at < end_utc,
            )
        )
        return int(count or 0)
