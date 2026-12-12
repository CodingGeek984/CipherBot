"""End-to-end user journey tests (Scenarios A, B, C, D) through the real aiogram Dispatcher."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import CallbackQuery, Chat, Message, Update, User as TgUser
from apscheduler.schedulers.asyncio import AsyncIOScheduler
import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.bot.handlers import register_handlers
from app.bot.keyboards.callbacks import (
    ChallengeCb,
    FocusCb,
    InboxCb,
    RetroCb,
    SettingsCb,
    TaskCb,
    TemplateCb,
)
from app.bot.middlewares import DbSessionMiddleware, UserMiddleware
from app.db.models import ChallengeStatus, FocusSessionStatus, TemplateCategory
from app.db.repositories.challenges import ChallengeRepository
from app.db.repositories.focus import FocusRepository
from app.db.repositories.inbox import InboxRepository
from app.db.repositories.retrospectives import RetrospectiveRepository
from app.db.repositories.tasks import TaskRepository
from app.db.repositories.templates import TemplateRepository
from app.db.repositories.users import UserRepository
from app.db.seeder import ensure_system_templates
from app.scheduler import jobs as scheduler_jobs


class FakeBotHarness:
    """Drives real aiogram Dispatcher updates and records all outgoing bot calls."""

    def __init__(
        self,
        session_maker: async_sessionmaker[AsyncSession],
        scheduler: AsyncIOScheduler,
    ) -> None:
        self.storage = MemoryStorage()
        self.dp = Dispatcher(storage=self.storage)
        self.dp.update.outer_middleware(DbSessionMiddleware(session_maker))
        self.dp.update.outer_middleware(UserMiddleware())
        register_handlers(self.dp)
        self.dp["scheduler"] = scheduler

        self.bot = Bot(token="123456:ABCDEF_E2E_FAKE_TOKEN_ONLY_FOR_TEST")
        self.sent_messages: list[tuple[int, str]] = []
        self.edited_messages: list[str] = []
        self.callback_answers: list[str] = []
        self._update_seq = 1

        async def _fake_request(_self, _bot, method, timeout=None):
            name = type(method).__name__
            if name == "SendMessage":
                self.sent_messages.append((int(method.chat_id), str(method.text)))
                return SimpleNamespace(
                    message_id=len(self.sent_messages),
                    chat=SimpleNamespace(id=method.chat_id),
                )
            if name == "EditMessageText":
                self.edited_messages.append(str(method.text))
                return True
            if name == "AnswerCallbackQuery":
                self.callback_answers.append(str(method.text or ""))
                return True
            if name == "GetMe":
                return SimpleNamespace(id=999, username="CipherE2EBot", is_bot=True)
            return True

        self.bot.session.make_request = _fake_request.__get__(  # type: ignore[method-assign]
            self.bot.session, type(self.bot.session)
        )

    async def send_text(
        self, user_id: int, text: str, *, first_name: str = "User", username: str | None = None
    ) -> None:
        uid = self._update_seq
        self._update_seq += 1
        upd = Update(
            update_id=uid,
            message=Message(
                message_id=uid,
                date=datetime.now(timezone.utc),
                chat=Chat(id=user_id, type="private"),
                from_user=TgUser(
                    id=user_id, is_bot=False, first_name=first_name, username=username
                ),
                text=text,
            ),
        )
        await self.dp.feed_update(self.bot, upd)

    async def tap(
        self, user_id: int, data: str, *, first_name: str = "User", username: str | None = None
    ) -> None:
        uid = self._update_seq
        self._update_seq += 1
        tg_user = TgUser(
            id=user_id, is_bot=False, first_name=first_name, username=username
        )
        msg = Message(
            message_id=uid,
            date=datetime.now(timezone.utc),
            chat=Chat(id=user_id, type="private"),
            from_user=TgUser(id=999, is_bot=True, first_name="CipherE2EBot"),
            text="anchor",
        )
        upd = Update(
            update_id=uid,
            callback_query=CallbackQuery(
                id=f"cb_{uid}",
                from_user=tg_user,
                chat_instance=str(user_id),
                message=msg,
                data=data,
            ),
        )
        await self.dp.feed_update(self.bot, upd)

    async def close(self) -> None:
        for r in list(self.dp.sub_routers):
            r._parent_router = None
        await self.bot.session.close()


@pytest.fixture
async def e2e_harness(
    test_session_maker: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr(scheduler_jobs, "async_session_maker", test_session_maker)
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.start()
    harness = FakeBotHarness(test_session_maker, scheduler)
    try:
        yield harness, scheduler
    finally:
        await harness.close()
        scheduler.shutdown(wait=False)


async def test_scenario_a_new_user_full_personal_journey(
    e2e_harness,
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """Scenario A: /start -> onboarding TZ -> /add task -> focus linked to task -> complete -> 1-tap done -> help."""
    harness, _ = e2e_harness
    uid = 7001

    # 1. /start registers new user & shows concise welcome + onboarding timezone picker
    await harness.send_text(uid, "/start", first_name="Артём", username=None)
    assert any("CipherBot" in txt and "<blockquote>" in txt for _, txt in harness.sent_messages)

    # 2. Pick timezone Europe/Moscow during onboarding
    await harness.tap(uid, SettingsCb(action="tz_set", value="Europe/Moscow", onboarding=1).pack())
    assert any("Готово!" in txt for txt in harness.edited_messages)

    # 3. Quick-add task via /add
    await harness.send_text(uid, "/add Сделать релиз v1.0")

    async with test_session_maker() as s:
        tasks = await TaskRepository(s).list_for_user(uid)
        assert len(tasks) == 1
        task_id = tasks[0].id

    # 4. Start 25-min focus timer linked to task
    await harness.tap(uid, FocusCb(action="pick_dur", value=25).pack())
    await harness.tap(uid, FocusCb(action="start_task", value=task_id, extra=25).pack())

    async with test_session_maker() as s:
        active_fs = await FocusRepository(s).get_active_for_user(uid)
        assert active_fs is not None and active_fs.linked_task_id == task_id
        fs_id = active_fs.id

    # 5. Simulate timer finishing -> bot notifies user
    await scheduler_jobs.complete_focus_session(harness.bot, fs_id)
    # 6. User taps 1-click "Засчитать задачу"
    await harness.tap(uid, FocusCb(action="complete_task", value=task_id).pack())

    # 7. Open "❓ Как пользоваться" in Settings
    await harness.tap(uid, SettingsCb(action="help").pack())
    assert any("Как пользоваться CipherBot" in txt for txt in harness.edited_messages)

    # Verify final DB state
    async with test_session_maker() as s:
        user = await UserRepository(s).get_by_id(uid)
        task = await TaskRepository(s).get_by_id(task_id, uid)
        fs = await FocusRepository(s).get_by_id(fs_id)
        assert user is not None and user.timezone == "Europe/Moscow"
        assert task is not None and task.is_done is True
        assert fs is not None and fs.status == FocusSessionStatus.COMPLETED.value


async def test_scenario_b_inbox_templates_and_clear_done(
    e2e_harness,
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """Scenario B: 3 inbox notes -> move 1 to tasks -> apply system template -> save own template -> clear done."""
    harness, _ = e2e_harness
    uid = 7002

    async with test_session_maker() as s:
        await ensure_system_templates(s)

    await harness.send_text(uid, "/inbox Мысль 1")
    await harness.send_text(uid, "/inbox Мысль 2")
    await harness.tap(uid, InboxCb(action="add", page=1).pack())
    await harness.send_text(uid, "Мысль 3")

    async with test_session_maker() as s:
        notes = await InboxRepository(s).list_for_user(uid)
        assert len(notes) == 3
        first_note_id = notes[0].id
        sys_tpl = next(
            t
            for t in await TemplateRepository(s).list_available(uid)
            if t.user_id is None and t.category == TemplateCategory.TASKS.value
        )
        sys_tpl_id = sys_tpl.id

    await harness.tap(uid, InboxCb(action="to_task", id=first_note_id, page=1).pack())
    await harness.tap(uid, TemplateCb(action="apply", id=sys_tpl_id).pack())
    await harness.tap(uid, TemplateCb(action="save_tasks").pack())
    await harness.send_text(uid, "Мой рабочий чеклист")

    async with test_session_maker() as s:
        tasks = await TaskRepository(s).list_for_user(uid)
        assert len(tasks) >= 5
        t_to_finish = tasks[0].id

    await harness.tap(uid, TaskCb(action="toggle", id=t_to_finish, page=1).pack())
    await harness.tap(uid, TaskCb(action="clear_done", page=1).pack())

    async with test_session_maker() as s:
        remaining_notes = await InboxRepository(s).list_for_user(uid)
        remaining_tasks = await TaskRepository(s).list_for_user(uid)
        personal_tpls = [
            t for t in await TemplateRepository(s).list_available(uid) if t.user_id == uid
        ]
        assert len(remaining_notes) == 2
        assert all(not t.is_done for t in remaining_tasks)
        assert len(personal_tpls) == 1 and personal_tpls[0].title == "Мой рабочий чеклист"


async def test_scenario_c_social_duel_two_users_support_and_finish(
    e2e_harness,
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """Scenario C: User 1 creates duel -> shares link -> User 2 joins via deep link -> check-ins -> support + cooldown -> finish."""
    harness, _ = e2e_harness
    u1, u2 = 7011, 7012

    await harness.tap(u1, ChallengeCb(action="pick_type", extra="duel").pack(), first_name="Макс")
    await harness.tap(u1, ChallengeCb(action="pick_goal", extra="tasks").pack(), first_name="Макс")
    await harness.send_text(u1, "Дуэль на 2 задачи", first_name="Макс")
    await harness.send_text(u1, "7", first_name="Макс")
    await harness.send_text(u1, "2", first_name="Макс")

    async with test_session_maker() as s:
        ch_list = await ChallengeRepository(s).list_for_user(u1)
        assert len(ch_list) == 1
        ch = ch_list[0]
        ch_id, invite_code = ch.id, ch.invite_code

    await harness.tap(u1, ChallengeCb(action="share", id=ch_id).pack(), first_name="Макс")
    assert any(invite_code in txt for txt in harness.edited_messages)

    await harness.send_text(u2, f"/start ch_{invite_code}", first_name="Оля", username="olya")

    async with test_session_maker() as s:
        u2_member = await ChallengeRepository(s).get_member(ch_id, u2)
        assert u2_member is not None
        u2_member_id = u2_member.id

    await harness.tap(u1, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Макс")

    before_msgs = len(harness.sent_messages)
    await harness.tap(
        u1, ChallengeCb(action="support", id=ch_id, extra=str(u2_member_id)).pack(), first_name="Макс"
    )
    assert any(chat == u2 and "Поддержка" in txt for chat, txt in harness.sent_messages[before_msgs:])

    harness.callback_answers.clear()
    await harness.tap(
        u1, ChallengeCb(action="support", id=ch_id, extra=str(u2_member_id)).pack(), first_name="Макс"
    )
    assert any("недавно" in ans.lower() for ans in harness.callback_answers)

    before_finish = len(harness.sent_messages)
    await harness.tap(u1, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Макс")

    async with test_session_maker() as s:
        finished = await ChallengeRepository(s).get_by_id(ch_id)
        assert finished is not None and finished.status == ChallengeStatus.FINISHED.value
    assert any(chat == u2 and "Дуэль завершена" in txt for chat, txt in harness.sent_messages[before_finish:])


async def test_scenario_d_team_pot_3_users_digest_and_retrospective(
    e2e_harness,
    test_session_maker: async_sessionmaker[AsyncSession],
) -> None:
    """Scenario D: 3 users in team pot (sum=5) -> digest -> Sunday retro -> reflection answer saved."""
    harness, _ = e2e_harness
    u1, u2, u3 = 7021, 7022, 7023

    await harness.tap(u1, ChallengeCb(action="pick_type", extra="team").pack(), first_name="Лидер")
    await harness.tap(u1, ChallengeCb(action="pick_goal", extra="tasks").pack(), first_name="Лидер")
    await harness.send_text(u1, "Общий котёл команды", first_name="Лидер")
    await harness.send_text(u1, "14", first_name="Лидер")
    await harness.send_text(u1, "5", first_name="Лидер")

    async with test_session_maker() as s:
        ch = (await ChallengeRepository(s).list_for_user(u1))[0]
        ch_id, code = ch.id, ch.invite_code
        await UserRepository(s).update_timezone(u1, "Europe/Moscow")
        await UserRepository(s).update_digest_hour(u1, 20)

    await harness.send_text(u2, f"/start ch_{code}", first_name="Дима")
    await harness.send_text(u3, f"/start ch_{code}", first_name="Лена")

    await harness.tap(u1, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Лидер")
    await harness.tap(u1, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Лидер")
    await harness.tap(u2, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Дима")
    await harness.tap(u2, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Дима")

    async with test_session_maker() as s:
        mid = await ChallengeRepository(s).get_by_id(ch_id)
        assert mid is not None and mid.status == ChallengeStatus.ACTIVE.value
        assert sum(m.progress for m in mid.members) == 4

    await harness.tap(u3, ChallengeCb(action="checkin", id=ch_id).pack(), first_name="Лена")
    async with test_session_maker() as s:
        done = await ChallengeRepository(s).get_by_id(ch_id)
        assert done is not None and done.status == ChallengeStatus.FINISHED.value
        assert sum(m.progress for m in done.members) == 5

    sunday_20_msk = datetime(2026, 12, 13, 17, 0, tzinfo=timezone.utc)
    before_jobs = len(harness.sent_messages)
    with patch("app.services.timezone.now_utc", return_value=sunday_20_msk):
        await scheduler_jobs.run_hourly_digest_job(harness.bot)
        await scheduler_jobs.run_weekly_retro_job(harness.bot)

    sent_to_u1 = [txt for chat, txt in harness.sent_messages[before_jobs:] if chat == u1]
    assert any("Сводка дня" in txt for txt in sent_to_u1)
    assert any("Итоги недели" in txt for txt in sent_to_u1)

    async with test_session_maker() as s:
        recents = await RetrospectiveRepository(s).list_recent(u1)
        assert len(recents) == 1
        retro_id = recents[0].id

    await harness.tap(u1, RetroCb(action="answer", id=retro_id).pack(), first_name="Лидер")
    await harness.send_text(u1, "Помогли утренние фокус-спринты и командный челлендж!", first_name="Лидер")

    async with test_session_maker() as s:
        saved = await RetrospectiveRepository(s).get_by_id(retro_id, u1)
        assert saved is not None
        assert saved.reflection_answer == "Помогли утренние фокус-спринты и командный челлендж!"
