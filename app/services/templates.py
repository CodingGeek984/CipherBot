"""Service for system and user templates (task packs & challenge presets)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import (
    Challenge,
    ChallengeGoalType,
    ChallengeType,
    Task,
    Template,
    TemplateCategory,
    User,
)
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.templates import TemplateRepository
from app.services.challenges import create_challenge


@dataclass(slots=True)
class ChallengeTemplateParams:
    title: str
    challenge_type: str
    goal_type: str
    target_value: int
    duration_days: int


def extract_task_items(payload: Any) -> list[str]:
    """Defensively extract a list of task strings from JSONB payload."""
    raw_items: list[Any] = []
    if isinstance(payload, list):
        raw_items = payload
    elif isinstance(payload, dict):
        for key in ("tasks", "items", "list"):
            candidate = payload.get(key)
            if isinstance(candidate, list):
                raw_items = candidate
                break

    result: list[str] = []
    for item in raw_items:
        if isinstance(item, str) and item.strip():
            result.append(item.strip())
        elif isinstance(item, dict):
            text_val = item.get("text") or item.get("title")
            if isinstance(text_val, str) and text_val.strip():
                result.append(text_val.strip())
    return result


def extract_challenge_params(
    payload: Any, fallback_title: str
) -> ChallengeTemplateParams:
    """Defensively extract challenge parameters from JSONB payload."""
    data = payload if isinstance(payload, dict) else {}

    raw_type = str(data.get("type", ChallengeType.DUEL.value)).lower()
    challenge_type = (
        raw_type
        if raw_type in {ChallengeType.DUEL.value, ChallengeType.TEAM.value}
        else ChallengeType.DUEL.value
    )

    raw_goal = str(data.get("goal_type", ChallengeGoalType.DAYS.value)).lower()
    goal_type = (
        raw_goal
        if raw_goal in {ChallengeGoalType.DAYS.value, ChallengeGoalType.TASKS.value}
        else ChallengeGoalType.DAYS.value
    )

    try:
        duration_days = max(1, int(data.get("duration_days", 7)))
    except (TypeError, ValueError):
        duration_days = 7

    try:
        target_value = max(1, int(data.get("target_value", duration_days)))
    except (TypeError, ValueError):
        target_value = duration_days

    title = str(data.get("title") or fallback_title).strip() or fallback_title
    return ChallengeTemplateParams(
        title=title,
        challenge_type=challenge_type,
        goal_type=goal_type,
        target_value=target_value,
        duration_days=duration_days,
    )


async def apply_tasks_template(
    session: AsyncSession, *, user: User, template: Template
) -> list[Task]:
    items = extract_task_items(template.payload)
    if not items:
        return []
    task_repo = TaskRepository(session)
    return await task_repo.create_many(user.id, items)


async def apply_challenge_template(
    session: AsyncSession, *, user: User, template: Template
) -> Challenge:
    params = extract_challenge_params(template.payload, template.title)
    return await create_challenge(
        session,
        creator=user,
        title=params.title,
        challenge_type=params.challenge_type,
        goal_type=params.goal_type,
        target_value=params.target_value,
        duration_days=params.duration_days,
    )


async def save_current_tasks_as_template(
    session: AsyncSession, *, user: User, title: str
) -> tuple[Template | None, str]:
    task_repo = TaskRepository(session)
    tasks = await task_repo.list_for_user(user.id, only_open=False, limit=50)
    if not tasks:
        return None, "Сейчас нет задач, чтобы сохранить их в шаблон."

    open_tasks = [t.text for t in tasks if not t.is_done]
    source_texts = open_tasks if open_tasks else [t.text for t in tasks]

    template_repo = TemplateRepository(session)
    template = await template_repo.create(
        user_id=user.id,
        title=title.strip(),
        category=TemplateCategory.TASKS.value,
        payload={"tasks": source_texts},
    )
    return template, f"Шаблон «{template.title}» сохранён ({len(source_texts)} шт.)."
