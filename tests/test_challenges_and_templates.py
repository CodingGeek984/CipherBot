"""Tests for duels, team challenges, deep links, support cooldown, and templates."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import ChallengeGoalType, ChallengeStatus, ChallengeType, TemplateCategory
from app.db.repositories.challenges import ChallengeRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.templates import TemplateRepository
from app.db.repositories.users import UserRepository
from app.db.seeder import ensure_system_templates
from app.services.challenges import (
    checkin_challenge,
    create_challenge,
    join_challenge_by_code,
    render_challenge_text,
    send_support_ping,
)
from app.services.templates import (
    apply_challenge_template,
    apply_tasks_template,
    extract_challenge_params,
    extract_task_items,
    save_current_tasks_as_template,
)


async def test_duel_join_idempotency_checkin_and_support_cooldown(
    db_session: AsyncSession,
) -> None:
    user_repo = UserRepository(db_session)
    u1, _ = await user_repo.get_or_create(
        user_id=4001, username="u1", full_name="Иван", default_timezone="UTC"
    )
    u2, _ = await user_repo.get_or_create(
        user_id=4002, username=None, full_name="Мария", default_timezone="UTC"
    )

    ch = await create_challenge(
        db_session,
        creator=u1,
        title="Неделя без сахара",
        challenge_type=ChallengeType.DUEL.value,
        goal_type=ChallengeGoalType.DAYS.value,
        target_value=7,
        duration_days=7,
    )

    # Join via deep link format ch_<code>
    joined_ch, joined_now, _ = await join_challenge_by_code(
        db_session, user=u2, invite_code=f"ch_{ch.invite_code}"
    )
    assert joined_ch is not None and joined_now is True

    # Duplicate join must NOT fail with IntegrityError
    joined_ch2, joined_now2, _ = await join_challenge_by_code(
        db_session, user=u2, invite_code=ch.invite_code.upper()
    )
    assert joined_ch2 is not None and joined_now2 is False

    # Check-in once per day for goal_type='days'
    t0 = datetime(2026, 12, 9, 10, 0, tzinfo=timezone.utc)
    with patch("app.services.timezone.now_utc", return_value=t0):
        res1 = await checkin_challenge(db_session, challenge_id=ch.id, user=u1)
        assert res1 is not None and res1.changed is True and res1.member.progress == 1

        res_dup = await checkin_challenge(db_session, challenge_id=ch.id, user=u1)
        assert res_dup is not None and res_dup.changed is False and res_dup.member.progress == 1

        # u1 cannot support self
        u1_member = await ChallengeRepository(db_session).get_member(ch.id, u1.id)
        u2_member = await ChallengeRepository(db_session).get_member(ch.id, u2.id)
        assert u1_member is not None and u2_member is not None

        self_support = await send_support_ping(
            db_session, challenge_id=ch.id, sender=u1, target_member_id=u1_member.id
        )
        assert self_support.allowed is False

        # u1 supports u2 (who hasn't checked in today) -> allowed
        sup1 = await send_support_ping(
            db_session, challenge_id=ch.id, sender=u1, target_member_id=u2_member.id
        )
        assert sup1.allowed is True and sup1.target_user_id == u2.id

        # Second support within 4 hours -> blocked by cooldown
        sup2 = await send_support_ping(
            db_session, challenge_id=ch.id, sender=u1, target_member_id=u2_member.id
        )
        assert sup2.allowed is False

    # After 4 hours + 1 minute -> allowed again!
    t_later = t0 + timedelta(hours=4, minutes=1)
    with patch("app.services.timezone.now_utc", return_value=t_later):
        sup3 = await send_support_ping(
            db_session, challenge_id=ch.id, sender=u1, target_member_id=u2_member.id
        )
        assert sup3.allowed is True

    card = render_challenge_text(joined_ch2, u1, bot_username="PacerTestBot")
    assert "https://t.me/PacerTestBot?start=ch_" in card
    assert "█" in card or "░" in card


async def test_team_challenge_finishes_when_shared_target_reached(
    db_session: AsyncSession,
) -> None:
    user_repo = UserRepository(db_session)
    u1, _ = await user_repo.get_or_create(user_id=4010, username="t1", full_name="T1")
    u2, _ = await user_repo.get_or_create(user_id=4011, username="t2", full_name="T2")

    team = await create_challenge(
        db_session,
        creator=u1,
        title="Общий котёл 3 задачи",
        challenge_type=ChallengeType.TEAM.value,
        goal_type=ChallengeGoalType.TASKS.value,
        target_value=3,
        duration_days=7,
    )
    await join_challenge_by_code(db_session, user=u2, invite_code=team.invite_code)

    r1 = await checkin_challenge(db_session, challenge_id=team.id, user=u1)
    r2 = await checkin_challenge(db_session, challenge_id=team.id, user=u2)
    assert r1 is not None and r1.finished_now is False
    assert r2 is not None and r2.finished_now is False

    r3 = await checkin_challenge(db_session, challenge_id=team.id, user=u1)
    assert r3 is not None and r3.finished_now is True
    assert r3.challenge.status == ChallengeStatus.FINISHED.value

    # Further check-in after finish is rejected cleanly
    r4 = await checkin_challenge(db_session, challenge_id=team.id, user=u2)
    assert r4 is not None and r4.changed is False


async def test_templates_visibility_apply_and_save_personal(
    db_session: AsyncSession,
) -> None:
    await ensure_system_templates(db_session)
    user_repo = UserRepository(db_session)
    u1, _ = await user_repo.get_or_create(user_id=4020, username="tpl1", full_name="Tpl1")
    u2, _ = await user_repo.get_or_create(user_id=4021, username="tpl2", full_name="Tpl2")

    tpl_repo = TemplateRepository(db_session)
    u1_templates = await tpl_repo.list_available(u1.id)
    assert any(t.user_id is None for t in u1_templates)

    # Apply system task template -> creates tasks for u1
    task_tpl = next(t for t in u1_templates if t.category == TemplateCategory.TASKS.value)
    created_tasks = await apply_tasks_template(db_session, user=u1, template=task_tpl)
    assert len(created_tasks) > 0

    # Apply system challenge template -> creates active challenge for u1
    ch_tpl = next(t for t in u1_templates if t.category == TemplateCategory.CHALLENGE.value)
    created_ch = await apply_challenge_template(db_session, user=u1, template=ch_tpl)
    assert created_ch.creator_id == u1.id and created_ch.status == "active"

    # Save u1's tasks as a personal template
    personal, _ = await save_current_tasks_as_template(
        db_session, user=u1, title="Мой утренний набор"
    )
    assert personal is not None and personal.user_id == u1.id

    # Personal template visible to u1, NOT visible to u2
    u1_ids = {t.id for t in await tpl_repo.list_available(u1.id)}
    u2_ids = {t.id for t in await tpl_repo.list_available(u2.id)}
    assert personal.id in u1_ids
    assert personal.id not in u2_ids

    # u2 cannot delete u1's template; u1 cannot delete system template
    assert await tpl_repo.delete_user_template(personal.id, u2.id) is False
    assert await tpl_repo.delete_user_template(task_tpl.id, u1.id) is False
    assert await tpl_repo.delete_user_template(personal.id, u1.id) is True

    # Defensive JSONB payload extraction
    assert extract_task_items(["A", " ", "B"]) == ["A", "B"]
    assert extract_task_items({"items": [{"title": "X"}, {"text": "Y"}]}) == ["X", "Y"]
    params = extract_challenge_params({"duration_days": -5, "target_value": "bad"}, "Fallback")
    assert params.duration_days == 1 and params.target_value == 1 and params.title == "Fallback"


async def test_duel_tasks_finishes_and_blocks_join_after_finish(
    db_session: AsyncSession,
) -> None:
    user_repo = UserRepository(db_session)
    u1, _ = await user_repo.get_or_create(user_id=4050, username=None, full_name="Duelist 1")
    u2, _ = await user_repo.get_or_create(user_id=4051, username=None, full_name="Duelist 2")
    u3, _ = await user_repo.get_or_create(user_id=4052, username=None, full_name="Latecomer")

    duel = await create_challenge(
        db_session,
        creator=u1,
        title="Гонка на 2 задачи",
        challenge_type=ChallengeType.DUEL.value,
        goal_type=ChallengeGoalType.TASKS.value,
        target_value=2,
        duration_days=5,
    )
    await join_challenge_by_code(db_session, user=u2, invite_code=duel.invite_code)

    # Nonexistent code
    missing, joined, _ = await join_challenge_by_code(db_session, user=u3, invite_code="nope999")
    assert missing is None and joined is False

    # u2 checks in today -> u1 cannot support u2 because u2 already checked in today
    await checkin_challenge(db_session, challenge_id=duel.id, user=u2)
    u2_member = await ChallengeRepository(db_session).get_member(duel.id, u2.id)
    assert u2_member is not None
    sup_already = await send_support_ping(
        db_session, challenge_id=duel.id, sender=u1, target_member_id=u2_member.id
    )
    assert sup_already.allowed is False

    # u2 reaches target_value (2) -> duel finishes immediately
    fin = await checkin_challenge(db_session, challenge_id=duel.id, user=u2)
    assert fin is not None and fin.finished_now is True
    assert fin.challenge.status == ChallengeStatus.FINISHED.value

    # Latecomer cannot join finished challenge
    fin_ch, joined_late, _ = await join_challenge_by_code(
        db_session, user=u3, invite_code=duel.invite_code
    )
    assert fin_ch is not None and joined_late is False
    assert await ChallengeRepository(db_session).get_member(duel.id, u3.id) is None


async def test_weekly_retrospective_filters_7_days_and_clamps_long_reflection(
    db_session: AsyncSession,
) -> None:
    from app.db.models import Task
    from app.db.repositories.retrospectives import RetrospectiveRepository
    from app.services.formatting import TELEGRAM_MAX_TEXT_LEN
    from app.services.retro import generate_retrospective, render_retrospective_text

    user, _ = await UserRepository(db_session).get_or_create(
        user_id=4060, username=None, full_name="Retro User", default_timezone="UTC"
    )
    fixed_now = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)

    # 2 tasks closed within last 7 days, 1 closed 12 days ago, 1 still open
    db_session.add_all(
        [
            Task(user_id=user.id, text="Recent 1", is_done=True, completed_at=fixed_now - timedelta(days=1)),
            Task(user_id=user.id, text="Recent 2", is_done=True, completed_at=fixed_now - timedelta(days=5)),
            Task(user_id=user.id, text="Old", is_done=True, completed_at=fixed_now - timedelta(days=12)),
            Task(user_id=user.id, text="Open", is_done=False, completed_at=None),
        ]
    )
    await db_session.commit()

    with patch("app.services.timezone.now_utc", return_value=fixed_now):
        retro1, stats1, created1 = await generate_retrospective(db_session, user)
        assert created1 is True
        assert stats1.tasks_closed == 2

        # Save gigantic reflection answer with HTML tags
        huge_answer = "<script>x</script> " + ("Очень длинный ответ " * 300)
        retro_repo = RetrospectiveRepository(db_session)
        await retro_repo.save_reflection(retro1.id, user.id, huge_answer)

        # Second run in same week updates same record without losing reflection_answer
        retro2, stats2, created2 = await generate_retrospective(db_session, user)
        assert created2 is False
        assert retro2.id == retro1.id
        assert retro2.reflection_answer is not None

        rendered = render_retrospective_text(retro2, stats2)
        assert len(rendered) <= TELEGRAM_MAX_TEXT_LEN
        assert "<script>" not in rendered
        assert "привыч" not in rendered.lower()

