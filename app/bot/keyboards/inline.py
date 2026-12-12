"""Inline keyboard builders for all CipherBot domains with pagination and FSM nav."""

from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder

from app.bot.keyboards.callbacks import (
    ChallengeCb,
    FocusCb,
    FsmCancelCb,
    InboxCb,
    NoopCb,
    RetroCb,
    SettingsCb,
    TaskCb,
    TemplateCb,
)
from app.db.models import (
    Challenge,
    ChallengeMember,
    ChallengeStatus,
    FocusSession,
    InboxItem,
    Task,
    Template,
    TemplateCategory,
    User,
)
from app.services.formatting import truncate
from app.services.timezone import POPULAR_TIMEZONES

PAGE_SIZE = 8


def fsm_cancel_kb(
    *,
    back_callback: str | None = None,
    back_label: str = "⬅️ Назад",
) -> InlineKeyboardMarkup:
    """Universal inline navigation for every FSM input step."""
    builder = InlineKeyboardBuilder()
    row: list[InlineKeyboardButton] = []
    if back_callback:
        row.append(InlineKeyboardButton(text=back_label, callback_data=back_callback))
    row.append(
        InlineKeyboardButton(
            text="❌ Отмена",
            callback_data=FsmCancelCb(action="cancel").pack(),
        )
    )
    builder.row(*row)
    return builder.as_markup()


def _append_pagination_row(
    builder: InlineKeyboardBuilder,
    *,
    page: int,
    total_pages: int,
    prev_cb: str,
    next_cb: str,
) -> None:
    if total_pages <= 1:
        return
    row: list[InlineKeyboardButton] = []
    if page > 1:
        row.append(InlineKeyboardButton(text="◀️", callback_data=prev_cb))
    row.append(
        InlineKeyboardButton(
            text=f"{page}/{total_pages}",
            callback_data=NoopCb(tag="pg").pack(),
        )
    )
    if page < total_pages:
        row.append(InlineKeyboardButton(text="▶️", callback_data=next_cb))
    builder.row(*row)


def tasks_kb(
    tasks: list[Task],
    *,
    delete_mode: bool = False,
    page: int = 1,
    total_pages: int = 1,
    has_done_tasks: bool = False,
    has_any_items: bool | None = None,
) -> InlineKeyboardMarkup:
    """Keyboard for the clean Tasks screen: toggle, paginate, add, clean up."""
    builder = InlineKeyboardBuilder()

    for task in tasks:
        if delete_mode:
            btn_text = f"🗑 {truncate(task.text, 34)}"
            cb = TaskCb(action="delete", id=task.id, page=page).pack()
        else:
            icon = "✅" if task.is_done else "⬜️"
            btn_text = f"{icon} {truncate(task.text, 34)}"
            cb = TaskCb(action="toggle", id=task.id, page=page).pack()
        builder.row(InlineKeyboardButton(text=btn_text, callback_data=cb))

    _append_pagination_row(
        builder,
        page=page,
        total_pages=total_pages,
        prev_cb=TaskCb(action="view", page=max(1, page - 1)).pack(),
        next_cb=TaskCb(action="view", page=min(total_pages, page + 1)).pack(),
    )

    builder.row(
        InlineKeyboardButton(
            text="➕ Задача",
            callback_data=TaskCb(action="add", page=page).pack(),
        )
    )

    utility_row: list[InlineKeyboardButton] = []
    if has_done_tasks and not delete_mode:
        utility_row.append(
            InlineKeyboardButton(
                text="🧹 Очистить выполненные",
                callback_data=TaskCb(action="clear_done", page=page).pack(),
            )
        )
    any_items = has_any_items if has_any_items is not None else bool(tasks)
    if any_items:
        if delete_mode:
            utility_row.append(
                InlineKeyboardButton(
                    text="↩️ Готово",
                    callback_data=TaskCb(action="view", page=page).pack(),
                )
            )
        else:
            utility_row.append(
                InlineKeyboardButton(
                    text="🗑 Удалить…",
                    callback_data=TaskCb(action="manage_del", page=page).pack(),
                )
            )
    if utility_row:
        builder.row(*utility_row)

    return builder.as_markup()


def inbox_kb(
    items: list[InboxItem],
    *,
    page: int = 1,
    total_pages: int = 1,
    start_index: int = 1,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="➕ Заметка",
            callback_data=InboxCb(action="add", page=page).pack(),
        )
    )
    for offset, item in enumerate(items):
        idx = start_index + offset
        builder.row(
            InlineKeyboardButton(
                text=f"➡️ #{idx} В задачи",
                callback_data=InboxCb(action="to_task", id=item.id, page=page).pack(),
            ),
            InlineKeyboardButton(
                text=f"🗑 #{idx}",
                callback_data=InboxCb(action="delete", id=item.id, page=page).pack(),
            ),
        )

    _append_pagination_row(
        builder,
        page=page,
        total_pages=total_pages,
        prev_cb=InboxCb(action="page", page=max(1, page - 1)).pack(),
        next_cb=InboxCb(action="page", page=min(total_pages, page + 1)).pack(),
    )
    return builder.as_markup()


def focus_duration_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🍅 25 мин", callback_data=FocusCb(action="pick_dur", value=25).pack()
        ),
        InlineKeyboardButton(
            text="🚀 50 мин", callback_data=FocusCb(action="pick_dur", value=50).pack()
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="⚙️ Своё время",
            callback_data=FocusCb(action="custom_dur").pack(),
        )
    )
    return builder.as_markup()


def focus_link_choice_kb(
    duration_minutes: int,
    *,
    has_tasks: bool,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="▶️ Просто фокус",
            callback_data=FocusCb(action="link_none", value=duration_minutes).pack(),
        )
    )
    if has_tasks:
        builder.row(
            InlineKeyboardButton(
                text="📋 Привязать задачу",
                callback_data=FocusCb(
                    action="link_task_list", value=duration_minutes
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Назад", callback_data=FocusCb(action="back").pack()
        )
    )
    return builder.as_markup()


def focus_pick_task_kb(tasks: list[Task], duration_minutes: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for task in tasks[:10]:
        builder.row(
            InlineKeyboardButton(
                text=f"⬜️ {truncate(task.text, 38)}",
                callback_data=FocusCb(
                    action="start_task", value=task.id, extra=duration_minutes
                ).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Назад",
            callback_data=FocusCb(action="pick_dur", value=duration_minutes).pack(),
        )
    )
    return builder.as_markup()


def focus_active_kb(session_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="🛑 Отменить спринт",
            callback_data=FocusCb(action="cancel", value=session_id).pack(),
        )
    )
    return builder.as_markup()


def focus_completed_kb(focus_session: FocusSession) -> InlineKeyboardMarkup | None:
    if not focus_session.linked_task_id:
        return None
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="✅ Засчитать задачу",
            callback_data=FocusCb(
                action="complete_task", value=focus_session.linked_task_id
            ).pack(),
        )
    )
    return builder.as_markup()


def challenges_menu_kb(
    challenges: list[Challenge],
    *,
    show_finished_btn: bool = True,
    page: int = 1,
    total_pages: int = 1,
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for ch in challenges:
        icon = "🤝" if ch.type == "team" else "⚔️"
        status_icon = "" if ch.status == ChallengeStatus.ACTIVE.value else "🏁 "
        builder.row(
            InlineKeyboardButton(
                text=f"{status_icon}{icon} {truncate(ch.title, 34)}",
                callback_data=ChallengeCb(action="view", id=ch.id).pack(),
            )
        )

    list_action = "list" if show_finished_btn else "finished_list"
    _append_pagination_row(
        builder,
        page=page,
        total_pages=total_pages,
        prev_cb=ChallengeCb(action=list_action, page=max(1, page - 1)).pack(),
        next_cb=ChallengeCb(action=list_action, page=min(total_pages, page + 1)).pack(),
    )

    builder.row(
        InlineKeyboardButton(
            text="⚔️ Новая дуэль",
            callback_data=ChallengeCb(action="pick_type", extra="duel").pack(),
        ),
        InlineKeyboardButton(
            text="🤝 Команда",
            callback_data=ChallengeCb(action="pick_type", extra="team").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="🔑 Войти по коду",
            callback_data=ChallengeCb(action="join_prompt").pack(),
        ),
        InlineKeyboardButton(
            text="📦 Шаблоны",
            callback_data=TemplateCb(action="list").pack(),
        ),
    )
    if show_finished_btn:
        builder.row(
            InlineKeyboardButton(
                text="🏁 Завершённые",
                callback_data=ChallengeCb(action="finished_list", page=1).pack(),
            )
        )
    else:
        builder.row(
            InlineKeyboardButton(
                text="🟢 Активные",
                callback_data=ChallengeCb(action="list", page=1).pack(),
            )
        )
    return builder.as_markup()


def challenge_detail_kb(
    challenge: Challenge,
    *,
    can_checkin: bool,
    supportable_members: list[ChallengeMember],
) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    if challenge.status == ChallengeStatus.ACTIVE.value and can_checkin:
        checkin_label = (
            "✅ Отметиться за сегодня"
            if challenge.goal_type == "days"
            else "✅ Засчитать +1 задачу"
        )
        builder.row(
            InlineKeyboardButton(
                text=checkin_label,
                callback_data=ChallengeCb(action="checkin", id=challenge.id).pack(),
            )
        )

    for member in supportable_members[:5]:
        name = member.user.display_name if member.user else f"#{member.user_id}"
        builder.row(
            InlineKeyboardButton(
                text=f"⚡ Поддержать {truncate(name, 22)}",
                callback_data=ChallengeCb(
                    action="support", id=challenge.id, extra=str(member.id)
                ).pack(),
            )
        )

    if challenge.status == ChallengeStatus.ACTIVE.value:
        builder.row(
            InlineKeyboardButton(
                text="📋 Поделиться ссылкой",
                callback_data=ChallengeCb(action="share", id=challenge.id).pack(),
            )
        )

    builder.row(
        InlineKeyboardButton(
            text="🔄 Обновить",
            callback_data=ChallengeCb(action="view", id=challenge.id).pack(),
        ),
        InlineKeyboardButton(
            text="⬅️ К списку",
            callback_data=ChallengeCb(action="list", page=1).pack(),
        ),
    )
    return builder.as_markup()


def challenge_share_kb(challenge_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Назад к челленджу",
            callback_data=ChallengeCb(action="view", id=challenge_id).pack(),
        )
    )
    return builder.as_markup()


def challenge_type_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⚔️ Дуэль (каждый за себя)",
            callback_data=ChallengeCb(action="pick_type", extra="duel").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="🤝 Командный («Общий котёл»)",
            callback_data=ChallengeCb(action="pick_type", extra="team").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Назад", callback_data=ChallengeCb(action="list", page=1).pack()
        ),
        InlineKeyboardButton(
            text="❌ Отмена", callback_data=FsmCancelCb(action="cancel").pack()
        ),
    )
    return builder.as_markup()


def challenge_goal_type_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="📅 По дням (1 отметка в сутки)",
            callback_data=ChallengeCb(action="pick_goal", extra="days").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="✅ По задачам (счётчик задач)",
            callback_data=ChallengeCb(action="pick_goal", extra="tasks").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ Назад", callback_data=ChallengeCb(action="list", page=1).pack()
        ),
        InlineKeyboardButton(
            text="❌ Отмена", callback_data=FsmCancelCb(action="cancel").pack()
        ),
    )
    return builder.as_markup()


def templates_list_kb(templates: list[Template]) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for tpl in templates[:15]:
        icon = "📋" if tpl.category == TemplateCategory.TASKS.value else "🏆"
        scope = "★" if tpl.user_id is None else "👤"
        builder.row(
            InlineKeyboardButton(
                text=f"{icon} {scope} {truncate(tpl.title, 32)}",
                callback_data=TemplateCb(action="view", id=tpl.id).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="💾 Сохранить мои задачи как шаблон",
            callback_data=TemplateCb(action="save_tasks").pack(),
        )
    )
    return builder.as_markup()


def template_detail_kb(template: Template, user_id: int) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    apply_label = (
        "🚀 Добавить задачи"
        if template.category == TemplateCategory.TASKS.value
        else "🚀 Запустить челлендж"
    )
    builder.row(
        InlineKeyboardButton(
            text=apply_label,
            callback_data=TemplateCb(action="apply", id=template.id).pack(),
        )
    )
    if template.user_id == user_id:
        builder.row(
            InlineKeyboardButton(
                text="🗑 Удалить шаблон",
                callback_data=TemplateCb(action="delete", id=template.id).pack(),
            )
        )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ К шаблонам",
            callback_data=TemplateCb(action="list").pack(),
        )
    )
    return builder.as_markup()


def settings_menu_kb(user: User) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    digest_status = (
        f"🔔 Дайджест: {user.digest_hour:02d}:00"
        if user.digest_hour is not None
        else "🔕 Дайджест: выключен"
    )
    builder.row(
        InlineKeyboardButton(
            text=f"🌍 Часовой пояс: {user.timezone}",
            callback_data=SettingsCb(action="tz_menu").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text=digest_status,
            callback_data=SettingsCb(action="digest_toggle").pack(),
        ),
        InlineKeyboardButton(
            text="🕒 Время",
            callback_data=SettingsCb(action="digest_hours").pack(),
        ),
    )
    builder.row(
        InlineKeyboardButton(
            text="❓ Как пользоваться",
            callback_data=SettingsCb(action="help").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="📊 Итоги недели",
            callback_data=SettingsCb(action="retro").pack(),
        ),
        InlineKeyboardButton(
            text="📦 Шаблоны",
            callback_data=SettingsCb(action="templates").pack(),
        ),
    )
    return builder.as_markup()


def help_kb() -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    builder.row(
        InlineKeyboardButton(
            text="⬅️ В настройки",
            callback_data=SettingsCb(action="menu").pack(),
        )
    )
    return builder.as_markup()


def timezone_picker_kb(*, onboarding: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for tz_name, label in POPULAR_TIMEZONES:
        builder.button(
            text=label,
            callback_data=SettingsCb(
                action="tz_set", value=tz_name, onboarding=int(onboarding)
            ).pack(),
        )
    builder.adjust(2)
    builder.row(
        InlineKeyboardButton(
            text="✍️ Ввести свой IANA-пояс",
            callback_data=SettingsCb(action="tz_custom").pack(),
        )
    )
    if onboarding:
        builder.row(
            InlineKeyboardButton(
                text="⏭ Пропустить (UTC)",
                callback_data=SettingsCb(
                    action="tz_set", value="UTC", onboarding=1
                ).pack(),
            )
        )
    else:
        builder.row(
            InlineKeyboardButton(
                text="⬅️ В настройки",
                callback_data=SettingsCb(action="menu").pack(),
            )
        )
    return builder.as_markup()


def digest_hours_kb(current_hour: int | None) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    for hour in range(24):
        mark = "• " if current_hour == hour else ""
        builder.button(
            text=f"{mark}{hour:02d}:00",
            callback_data=SettingsCb(action="digest_set", value=str(hour)).pack(),
        )
    builder.adjust(4)
    builder.row(
        InlineKeyboardButton(
            text="🔕 Выключить дайджест",
            callback_data=SettingsCb(action="digest_set", value="off").pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="⬅️ В настройки",
            callback_data=SettingsCb(action="menu").pack(),
        )
    )
    return builder.as_markup()


def retro_kb(retro_id: int, *, has_answer: bool = False) -> InlineKeyboardMarkup:
    builder = InlineKeyboardBuilder()
    label = "✏️ Изменить ответ" if has_answer else "✍️ Ответить"
    builder.row(
        InlineKeyboardButton(
            text=label,
            callback_data=RetroCb(action="answer", id=retro_id).pack(),
        )
    )
    builder.row(
        InlineKeyboardButton(
            text="📜 История недель",
            callback_data=RetroCb(action="history").pack(),
        ),
        InlineKeyboardButton(
            text="⬅️ В настройки",
            callback_data=SettingsCb(action="menu").pack(),
        ),
    )
    return builder.as_markup()
