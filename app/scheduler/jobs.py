"""APScheduler background jobs: focus timers, hourly digest, weekly retro, challenge finish."""

from __future__ import annotations

from datetime import timedelta
import logging

from aiogram import Bot
from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from apscheduler.triggers.date import DateTrigger

from app.bot.keyboards.inline import focus_completed_kb, retro_kb
from app.config import get_settings
from app.db.base import async_session_maker
from app.db.models import (
    ChallengeType,
    FocusSession,
    FocusSessionStatus,
)
from app.db.repositories.challenges import ChallengeRepository
from app.db.repositories.focus import FocusRepository
from app.db.repositories.retrospectives import RetrospectiveRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.users import UserRepository
from app.services import timezone as tz_service
from app.services.formatting import esc, fmt_minutes, fmt_tasks, truncate
from app.services.retro import generate_retrospective, render_retrospective_text
from app.services.telegram import safe_send_message

logger = logging.getLogger(__name__)


def focus_job_id(session_id: int) -> str:
    return f"focus_session_{session_id}"


def schedule_focus_job(
    scheduler: AsyncIOScheduler,
    bot: Bot,
    focus_session: FocusSession,
) -> None:
    """Schedule one-shot job to complete and notify a focus sprint at ends_at (UTC)."""
    job_id = focus_job_id(focus_session.id)
    run_date_utc = tz_service.ensure_utc(focus_session.ends_at)
    scheduler.add_job(
        complete_focus_session,
        trigger=DateTrigger(run_date=run_date_utc, timezone="UTC"),
        id=job_id,
        replace_existing=True,
        kwargs={"bot": bot, "session_id": focus_session.id},
        misfire_grace_time=300,
    )
    logger.info(
        "Scheduled focus session #%s for user %s at %s",
        focus_session.id,
        focus_session.user_id,
        run_date_utc.isoformat(),
    )


def cancel_focus_job(scheduler: AsyncIOScheduler, session_id: int) -> None:
    """Remove scheduled focus completion job if present."""
    try:
        scheduler.remove_job(focus_job_id(session_id))
    except JobLookupError:
        logger.debug("Focus job #%s was already removed or executed.", session_id)


async def complete_focus_session(bot: Bot, session_id: int) -> None:
    """Mark an active focus session completed and notify the user."""
    async with async_session_maker() as db_session:
        repo = FocusRepository(db_session)
        focus_session, changed = await repo.set_status(
            session_id,
            FocusSessionStatus.COMPLETED,
            only_if_active=True,
        )
        if focus_session is None or not changed:
            return

        lines = [
            f"⏱ <b>Фокус-спринт завершён</b> · {fmt_minutes(focus_session.duration_minutes)}",
            "",
            "<blockquote>Отличная работа — сделай короткую паузу.</blockquote>",
        ]
        if focus_session.linked_task:
            lines.append(
                f"\n📋 Задача: <i>{esc(truncate(focus_session.linked_task.text, 200))}</i>"
            )

        kb = focus_completed_kb(focus_session)
        await safe_send_message(
            bot,
            focus_session.user_id,
            "\n".join(lines),
            reply_markup=kb,
        )


async def restore_active_focus_sessions(
    scheduler: AsyncIOScheduler, bot: Bot
) -> None:
    """Restore all active focus timers from PostgreSQL on startup.

    - If ends_at is already in the past: complete and notify immediately.
    - If ends_at is in the future: re-register job in APScheduler.
    """
    async with async_session_maker() as db_session:
        active_sessions = await FocusRepository(db_session).list_all_active()

    current_utc = tz_service.now_utc()
    expired_ids: list[int] = []
    rescheduled = 0

    for fs in active_sessions:
        if tz_service.ensure_utc(fs.ends_at) <= current_utc:
            expired_ids.append(fs.id)
        else:
            schedule_focus_job(scheduler, bot, fs)
            rescheduled += 1

    for sid in expired_ids:
        await complete_focus_session(bot, sid)

    logger.info(
        "Focus timer recovery complete: %s expired completed, %s rescheduled.",
        len(expired_ids),
        rescheduled,
    )


async def run_hourly_digest_job(bot: Bot) -> None:
    """Send daily digest to users whose local hour matches their digest_hour."""
    async with async_session_maker() as db_session:
        users = await UserRepository(db_session).list_with_digest_enabled()
        task_repo = TaskRepository(db_session)
        ch_repo = ChallengeRepository(db_session)

        sent = 0
        for user in users:
            try:
                local_dt = tz_service.now_local(user.timezone)
                if user.digest_hour != local_dt.hour:
                    continue

                local_today = local_dt.date()
                open_tasks = await task_repo.count_open(user.id)
                active_challenges = await ch_repo.list_for_user(
                    user.id, active_only=True
                )

                summary_lines = [f"Открытых задач: <b>{fmt_tasks(open_tasks)}</b>"]
                if active_challenges:
                    pending_ch = sum(
                        1
                        for ch in active_challenges
                        if not any(
                            m.user_id == user.id and m.last_checkin_date == local_today
                            for m in ch.members
                        )
                    )
                    summary_lines.append(
                        f"Активных челленджей: <b>{len(active_challenges)}</b>"
                        + (f" (ждут отметки: {pending_ch})" if pending_ch else "")
                    )

                lines = [
                    f"☀️ <b>Сводка дня</b> · <i>{local_today.strftime('%d.%m')}</i>",
                    "",
                    "<blockquote>" + "\n".join(summary_lines) + "</blockquote>",
                ]

                if active_challenges:
                    lines.append("")
                    for ch in active_challenges[:4]:
                        me_member = next(
                            (m for m in ch.members if m.user_id == user.id), None
                        )
                        done_mark = (
                            "✅"
                            if me_member and me_member.last_checkin_date == local_today
                            else "⬜️"
                        )
                        lines.append(f"{done_mark} {esc(ch.title)}")

                lines.append("\nОткрой «📋 Задачи», чтобы наметить главный шаг.")

                ok = await safe_send_message(bot, user.id, "\n".join(lines))
                if ok:
                    sent += 1
            except Exception:
                logger.exception("Failed to process daily digest for user %s", user.id)

        if sent:
            logger.info("Daily digest job sent %s messages.", sent)


async def run_weekly_retro_job(bot: Bot) -> None:
    """Send weekly retrospective on configured weekday/hour in each user's local timezone."""
    settings = get_settings()
    async with async_session_maker() as db_session:
        users = await UserRepository(db_session).list_all()
        retro_repo = RetrospectiveRepository(db_session)

        sent = 0
        for user in users:
            try:
                local_dt = tz_service.now_local(user.timezone)
                if (
                    local_dt.weekday() != settings.retro_weekday
                    or local_dt.hour != settings.retro_hour
                ):
                    continue

                wk_start = tz_service.week_start_local(user.timezone, local_dt.date())
                existing = await retro_repo.get_by_user_and_week(user.id, wk_start)
                if existing is not None:
                    continue

                retro, stats, _ = await generate_retrospective(db_session, user)
                ok = await safe_send_message(
                    bot,
                    user.id,
                    render_retrospective_text(retro, stats),
                    reply_markup=retro_kb(
                        retro.id, has_answer=bool(retro.reflection_answer)
                    ),
                )
                if ok:
                    sent += 1
            except Exception:
                logger.exception(
                    "Failed to process weekly retrospective for user %s", user.id
                )

        if sent:
            logger.info("Weekly retrospective job sent %s summaries.", sent)


async def run_challenge_expiration_job(bot: Bot) -> None:
    """Finish challenges whose end_date has passed and notify participants."""
    cutoff = tz_service.today_local("UTC") - timedelta(days=1)
    async with async_session_maker() as db_session:
        repo = ChallengeRepository(db_session)
        expired = await repo.list_expired_active(cutoff)

        for challenge in expired:
            await repo.mark_finished(challenge)
            sorted_members = sorted(
                challenge.members, key=lambda m: (-m.progress, m.joined_at)
            )
            if challenge.type == ChallengeType.TEAM.value:
                total = sum(m.progress for m in sorted_members)
                verdict = (
                    "Общая цель достигнута!"
                    if total >= challenge.target_value
                    else f"Итоговый результат команды: {total}/{challenge.target_value}"
                )
            else:
                if sorted_members and sorted_members[0].progress > 0:
                    top = sorted_members[0]
                    winner_name = (
                        top.user.display_name if top.user else f"#{top.user_id}"
                    )
                    verdict = f"Победитель: <b>{esc(winner_name)}</b> ({top.progress})"
                else:
                    verdict = "Челлендж завершён по сроку."

            msg = (
                f"🏁 <b>Челлендж завершён: {esc(challenge.title)}</b>\n\n"
                f"<blockquote>{verdict}</blockquote>\n\n"
                "Подробности — в разделе «🏆 Челленджи» → «🏁 Завершённые»."
            )
            for member in challenge.members:
                await safe_send_message(bot, member.user_id, msg)

        if expired:
            logger.info("Finished %s expired challenges.", len(expired))


def setup_scheduler(bot: Bot) -> AsyncIOScheduler:
    """Create and configure AsyncIOScheduler with periodic CipherBot jobs."""
    scheduler = AsyncIOScheduler(timezone="UTC")

    scheduler.add_job(
        run_hourly_digest_job,
        trigger=CronTrigger(minute=0),
        id="hourly_daily_digest",
        replace_existing=True,
        kwargs={"bot": bot},
        misfire_grace_time=300,
    )
    scheduler.add_job(
        run_weekly_retro_job,
        trigger=CronTrigger(minute=5),
        id="hourly_weekly_retro",
        replace_existing=True,
        kwargs={"bot": bot},
        misfire_grace_time=300,
    )
    scheduler.add_job(
        run_challenge_expiration_job,
        trigger=CronTrigger(minute=15),
        id="hourly_challenge_expiration",
        replace_existing=True,
        kwargs={"bot": bot},
        misfire_grace_time=300,
    )
    return scheduler
