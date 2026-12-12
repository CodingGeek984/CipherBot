"""Repository for Template persistence."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Template


class TemplateRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def get_by_id(self, template_id: int) -> Template | None:
        return await self.session.get(Template, template_id)

    async def list_available(
        self, user_id: int, *, category: str | None = None
    ) -> list[Template]:
        stmt = select(Template).where(
            or_(Template.user_id.is_(None), Template.user_id == user_id)
        )
        if category is not None:
            stmt = stmt.where(Template.category == category)
        stmt = stmt.order_by(Template.user_id.is_not(None), Template.id.asc())
        result = await self.session.scalars(stmt)
        return list(result.all())

    async def create(
        self,
        *,
        user_id: int | None,
        title: str,
        category: str,
        payload: dict[str, Any] | list[Any],
    ) -> Template:
        template = Template(
            user_id=user_id,
            title=title.strip(),
            category=category,
            payload=payload,
        )
        self.session.add(template)
        await self.session.commit()
        await self.session.refresh(template)
        return template

    async def delete_user_template(self, template_id: int, user_id: int) -> bool:
        result = await self.session.execute(
            delete(Template).where(
                Template.id == template_id,
                Template.user_id == user_id,
            )
        )
        await self.session.commit()
        return bool(result.rowcount)
