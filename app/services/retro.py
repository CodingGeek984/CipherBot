"""Weekly retrospective statistics and rendering service."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Retrospective, User
from app.db.repositories.retrospectives import RetrospectiveRepository
from app.db.repositories.tasks import TaskRepository
from app.services.formatting import (
    clamp_html_message,
    esc,
    fmt_tasks,
    truncate,
)
from app.services.timezone import local_date_range_to_utc, today_local, week_start_local

REFLECTION_QUESTION = "Что помогло удержать темп на этой неделе, а что сбило?"


@dataclass(slots=True)
class WeeklyStats:
    week_start: date
    period_start: date
    period_end: date
    tasks_closed: int


async def compute_weekly_stats(session: AsyncSession, user: User) -> WeeklyStats:
    """Compute last 7 days statistics in user's local timezone."""
    end_d = today_local(user.timezone)
    start_d = end_d - timedelta(days=6)
    wk_start = week_start_local(user.timezone, end_d)

    start_utc, end_utc = local_date_range_to_utc(user.timezone, start_d, end_d)
    tasks_closed = await TaskRepository(session).count_completed_between(
        user.id, start_utc, end_utc
    )

    return WeeklyStats(
        week_start=wk_start,
        period_start=start_d,
        period_end=end_d,
        tasks_closed=tasks_closed,
    )


async def generate_retrospective(
    session: AsyncSession, user: User
) -> tuple[Retrospective, WeeklyStats, bool]:
    """Upsert this week's retrospective and return (retro, stats, created_now)."""
    stats = await compute_weekly_stats(session, user)
    retro_repo = RetrospectiveRepository(session)
    retro, created = await retro_repo.upsert_for_week(
        user_id=user.id,
        week_start=stats.week_start,
        tasks_closed=stats.tasks_closed,
    )
    return retro, stats, created


def render_retrospective_text(retro: Retrospective, stats: WeeklyStats) -> str:
    lines = [
        f"📊 <b>Итоги недели</b> · <i>{stats.period_start.strftime('%d.%m')} — {stats.period_end.strftime('%d.%m')}</i>",
        "",
        f"<blockquote>Закрыто задач: <b>{fmt_tasks(stats.tasks_closed)}</b></blockquote>",
        "",
        f"💭 <i>{REFLECTION_QUESTION}</i>",
    ]
    if retro.reflection_answer:
        lines.append("")
        lines.append(
            f"<blockquote><b>Твоя заметка:</b>\n{esc(truncate(retro.reflection_answer, 1500))}</blockquote>"
        )
    return clamp_html_message("\n".join(lines))
