"""Business logic for Duels, Team Challenges, Check-ins, and Support Pings."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
import secrets
import string

from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.db.models import (
    Challenge,
    ChallengeGoalType,
    ChallengeMember,
    ChallengeStatus,
    ChallengeType,
    User,
)
from app.db.repositories.challenges import ChallengeRepository
from app.services import timezone as tz_service
from app.services.formatting import (
    clamp_html_message,
    esc,
    fmt_days,
    fmt_tasks,
    render_progress_bar,
    truncate,
)

_INVITE_ALPHABET = string.ascii_lowercase + string.digits


def generate_invite_code(length: int = 8) -> str:
    return "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(length))


@dataclass(slots=True)
class ChallengeCheckinResult:
    challenge: Challenge
    member: ChallengeMember
    changed: bool
    message: str
    finished_now: bool = False


@dataclass(slots=True)
class SupportResult:
    allowed: bool
    message: str
    target_user_id: int | None = None
    target_name: str | None = None
    challenge_title: str | None = None


async def create_challenge(
    session: AsyncSession,
    *,
    creator: User,
    title: str,
    challenge_type: str,
    goal_type: str,
    target_value: int,
    duration_days: int,
) -> Challenge:
    repo = ChallengeRepository(session)
    start_d = tz_service.today_local(creator.timezone)
    end_d = start_d + timedelta(days=max(1, duration_days) - 1)

    invite_code = generate_invite_code()
    for _ in range(5):
        if await repo.get_by_invite_code(invite_code) is None:
            break
        invite_code = generate_invite_code()

    return await repo.create(
        creator_id=creator.id,
        title=title,
        challenge_type=challenge_type,
        goal_type=goal_type,
        target_value=max(1, target_value),
        duration_days=max(1, duration_days),
        invite_code=invite_code,
        start_date=start_d,
        end_date=end_d,
    )


async def join_challenge_by_code(
    session: AsyncSession, *, user: User, invite_code: str
) -> tuple[Challenge | None, bool, str]:
    """Join a challenge by code. Returns (challenge, joined_now, message)."""
    repo = ChallengeRepository(session)
    clean_code = invite_code.strip().lower()
    if clean_code.startswith("ch_"):
        clean_code = clean_code[3:]

    challenge = await repo.get_by_invite_code(clean_code)
    if challenge is None:
        return None, False, "Челлендж с таким кодом не найден."
    if challenge.status != ChallengeStatus.ACTIVE.value:
        return challenge, False, "Этот челлендж уже завершён."

    _, joined_now = await repo.add_member(challenge.id, user.id)
    reloaded = await repo.get_by_id(challenge.id)
    if joined_now:
        return reloaded, True, f"Ты в деле! Присоединился к челленджу «{challenge.title}»."
    return reloaded, False, f"Ты уже участвуешь в челлендже «{challenge.title}»."


async def checkin_challenge(
    session: AsyncSession, *, challenge_id: int, user: User
) -> ChallengeCheckinResult | None:
    repo = ChallengeRepository(session)
    challenge = await repo.get_by_id(challenge_id)
    if challenge is None:
        return None
    member = await repo.get_member(challenge_id, user.id)
    if member is None:
        return None

    if challenge.status != ChallengeStatus.ACTIVE.value:
        return ChallengeCheckinResult(
            challenge=challenge,
            member=member,
            changed=False,
            message="Этот челлендж уже завершён.",
        )

    local_today = tz_service.today_local(user.timezone)
    once_per_day = challenge.goal_type == ChallengeGoalType.DAYS.value
    if once_per_day and member.last_checkin_date == local_today:
        return ChallengeCheckinResult(
            challenge=challenge,
            member=member,
            changed=False,
            message="Сегодня ты уже отметился — отличный темп!",
        )

    member, updated = await repo.update_member_checkin(
        member, local_today, increment=1, once_per_day=once_per_day
    )
    if not updated:
        return ChallengeCheckinResult(
            challenge=challenge,
            member=member,
            changed=False,
            message="Сегодня ты уже отметился — отличный темп!",
        )
    challenge = await repo.get_by_id(challenge_id)
    assert challenge is not None

    finished_now = False
    if challenge.type == ChallengeType.TEAM.value:
        total_progress = sum(m.progress for m in challenge.members)
        if total_progress >= challenge.target_value:
            challenge = await repo.mark_finished(challenge)
            challenge = await repo.get_by_id(challenge_id)
            assert challenge is not None
            finished_now = True
    else:
        if (
            challenge.goal_type == ChallengeGoalType.TASKS.value
            and member.progress >= challenge.target_value
        ) or (
            challenge.goal_type == ChallengeGoalType.DAYS.value
            and member.progress >= challenge.target_value
            and local_today >= challenge.end_date
        ):
            challenge = await repo.mark_finished(challenge)
            challenge = await repo.get_by_id(challenge_id)
            assert challenge is not None
            finished_now = True

    unit = (
        "день засчитан"
        if challenge.goal_type == ChallengeGoalType.DAYS.value
        else "+1 задача в зачёт"
    )
    return ChallengeCheckinResult(
        challenge=challenge,
        member=member,
        changed=True,
        message=f"Отметка принята ({unit})!",
        finished_now=finished_now,
    )


async def send_support_ping(
    session: AsyncSession,
    *,
    challenge_id: int,
    sender: User,
    target_member_id: int,
) -> SupportResult:
    repo = ChallengeRepository(session)
    challenge = await repo.get_by_id(challenge_id)
    if challenge is None:
        return SupportResult(allowed=False, message="Челлендж не найден.")

    sender_member = await repo.get_member(challenge_id, sender.id)
    if sender_member is None:
        return SupportResult(allowed=False, message="Ты не состоишь в этом челлендже.")

    target_member = await repo.get_member_by_id(target_member_id)
    if target_member is None or target_member.challenge_id != challenge_id:
        return SupportResult(allowed=False, message="Участник не найден.")

    if target_member.user_id == sender.id:
        return SupportResult(allowed=False, message="Поддерживать можно только друзей 😉")

    target_tz = target_member.user.timezone if target_member.user else "UTC"
    if target_member.last_checkin_date == tz_service.today_local(target_tz):
        return SupportResult(
            allowed=False, message="Этот участник уже отметился сегодня!"
        )

    cooldown_hours = get_settings().support_cooldown_hours
    current_utc = tz_service.now_utc()
    if target_member.last_supported_at is not None:
        elapsed = current_utc - tz_service.ensure_utc(target_member.last_supported_at)
        cooldown = timedelta(hours=cooldown_hours)
        if elapsed < cooldown:
            remaining_min = max(1, int((cooldown - elapsed).total_seconds() // 60))
            hours, mins = divmod(remaining_min, 60)
            wait_str = f"{hours} ч {mins} мин" if hours else f"{mins} мин"
            return SupportResult(
                allowed=False,
                message=f"Другу уже отправляли поддержку недавно. Попробуй через {wait_str}.",
            )

    await repo.update_member_supported_at(target_member, current_utc)
    target_name = (
        target_member.user.display_name
        if target_member.user
        else f"Участник #{target_member.user_id}"
    )
    return SupportResult(
        allowed=True,
        message=f"Отправил тёплый пинг для {target_name} ⚡",
        target_user_id=target_member.user_id,
        target_name=target_name,
        challenge_title=challenge.title,
    )


def get_supportable_members(
    challenge: Challenge, viewer_id: int
) -> list[ChallengeMember]:
    """Return other members who have not checked in today yet."""
    if challenge.status != ChallengeStatus.ACTIVE.value:
        return []
    result: list[ChallengeMember] = []
    for member in challenge.members:
        if member.user_id == viewer_id:
            continue
        member_tz = member.user.timezone if member.user else "UTC"
        if member.last_checkin_date != tz_service.today_local(member_tz):
            result.append(member)
    return result


def build_invite_link(bot_username: str | None, invite_code: str) -> str | None:
    if not bot_username:
        return None
    return f"https://t.me/{bot_username}?start=ch_{invite_code}"


def render_challenge_text(
    challenge: Challenge,
    viewer: User,
    bot_username: str | None = None,
) -> str:
    """Render Duel or Team challenge card with progress bars, leader, and invite link."""
    is_team = challenge.type == ChallengeType.TEAM.value
    type_label = "🤝 Командный челлендж" if is_team else "⚔️ Дуэль"
    status_label = (
        "🟢 Активен" if challenge.status == ChallengeStatus.ACTIVE.value else "🏁 Завершён"
    )
    goal_text = (
        fmt_days(challenge.target_value)
        if challenge.goal_type == ChallengeGoalType.DAYS.value
        else fmt_tasks(challenge.target_value)
    )
    unit_short = "дн." if challenge.goal_type == ChallengeGoalType.DAYS.value else "зад."

    lines = [
        f"<b>{type_label}: {esc(challenge.title)}</b>",
        f"<blockquote>{status_label} · Цель: <b>{goal_text}</b> · "
        f"{challenge.start_date.strftime('%d.%m')}–{challenge.end_date.strftime('%d.%m.%Y')}</blockquote>",
        "",
    ]

    sorted_members = sorted(
        challenge.members, key=lambda m: (-m.progress, m.joined_at)
    )

    if is_team:
        total = sum(m.progress for m in sorted_members)
        remaining = max(0, challenge.target_value - total)
        bar = render_progress_bar(total, challenge.target_value)
        lines.append("<b>Общий котёл:</b>")
        lines.append(f"<code>{bar}</code> ({total}/{challenge.target_value} {unit_short})")
        if remaining > 0:
            rem_label = (
                fmt_days(remaining)
                if challenge.goal_type == ChallengeGoalType.DAYS.value
                else fmt_tasks(remaining)
            )
            lines.append(f"Осталось до цели: <b>{rem_label}</b>")
        else:
            lines.append("🎉 <b>Общая цель достигнута!</b>")
        lines.append("")
        lines.append("<b>Вклад участников:</b>")
        for idx, member in enumerate(sorted_members, start=1):
            name = esc(member.user.display_name if member.user else f"#{member.user_id}")
            member_tz = member.user.timezone if member.user else "UTC"
            today_mark = "✅" if member.last_checkin_date == tz_service.today_local(member_tz) else "⬜️"
            you_tag = " (ты)" if member.user_id == viewer.id else ""
            lines.append(
                f"{idx}. {today_mark} {name}{you_tag} — <b>{member.progress}</b> {unit_short}"
            )
    else:
        if sorted_members and sorted_members[0].progress > 0:
            top_score = sorted_members[0].progress
            leaders = [
                esc(m.user.display_name if m.user else f"#{m.user_id}")
                for m in sorted_members
                if m.progress == top_score
            ]
            if len(leaders) == 1:
                lines.append(f"👑 Лидер: <b>{leaders[0]}</b> ({top_score} {unit_short})")
            else:
                lines.append(f"🤝 Ничья на вершине: <b>{', '.join(leaders)}</b> ({top_score} {unit_short})")
            lines.append("")

        lines.append("<b>Участники:</b>")
        for member in sorted_members:
            name = esc(member.user.display_name if member.user else f"#{member.user_id}")
            member_tz = member.user.timezone if member.user else "UTC"
            today_mark = "✅" if member.last_checkin_date == tz_service.today_local(member_tz) else "⬜️"
            you_tag = " (ты)" if member.user_id == viewer.id else ""
            bar = render_progress_bar(member.progress, challenge.target_value)
            lines.append(
                f"{today_mark} <b>{name}</b>{you_tag}\n"
                f"<code>{bar}</code> ({member.progress}/{challenge.target_value} {unit_short})"
            )

    if challenge.status == ChallengeStatus.ACTIVE.value:
        lines.append("")
        lines.append(f"🔑 Код приглашения: <code>{esc(challenge.invite_code)}</code>")
        link = build_invite_link(bot_username, challenge.invite_code)
        if link:
            lines.append(f"🔗 Ссылка: {esc(link)}")

    return clamp_html_message("\n".join(lines))
