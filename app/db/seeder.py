"""Idempotent seeder for built-in system templates (only inserts if missing)."""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChallengeGoalType, ChallengeType, Template, TemplateCategory

logger = logging.getLogger(__name__)

SYSTEM_TEMPLATES: list[dict[str, Any]] = [
    {
        "title": "Учебный спринт",
        "category": TemplateCategory.TASKS.value,
        "payload": {
            "tasks": [
                "Выбрать 1 главную тему и разбить на 3 подтемы",
                "Пройти 2 фокус-сессии по 25 минут без телефона",
                "Сделать короткий конспект своими словами",
                "Решить 3 практические задачи для закрепления",
            ]
        },
    },
    {
        "title": "Базовый режим",
        "category": TemplateCategory.TASKS.value,
        "payload": {
            "tasks": [
                "Определить 3 главные задачи дня",
                "Разобрать инбокс и закрыть мелкие хвосты",
                "Сделать 1 фокус-спринт на самую важную задачу",
                "Подвести итог дня и накидать план на завтра",
            ]
        },
    },
    {
        "title": "Неделя без залипания",
        "category": TemplateCategory.CHALLENGE.value,
        "payload": {
            "title": "Неделя без залипания",
            "type": ChallengeType.DUEL.value,
            "goal_type": ChallengeGoalType.DAYS.value,
            "target_value": 7,
            "duration_days": 7,
        },
    },
    {
        "title": "Командный рывок: 30 дней",
        "category": TemplateCategory.CHALLENGE.value,
        "payload": {
            "title": "Командный рывок: 30 дней",
            "type": ChallengeType.TEAM.value,
            "goal_type": ChallengeGoalType.DAYS.value,
            "target_value": 30,
            "duration_days": 14,
        },
    },
]


async def ensure_system_templates(session: AsyncSession) -> int:
    """Insert system templates only if none exist yet in the database."""
    existing_count = await session.scalar(
        select(func.count(Template.id)).where(Template.user_id.is_(None))
    )
    if existing_count and existing_count > 0:
        logger.debug(
            "System templates already present (%s found); skipping seed.", existing_count
        )
        return 0

    created = 0
    for item in SYSTEM_TEMPLATES:
        session.add(
            Template(
                user_id=None,
                title=item["title"],
                category=item["category"],
                payload=item["payload"],
            )
        )
        created += 1
    await session.commit()
    logger.info("Seeded %s default system templates.", created)
    return created
