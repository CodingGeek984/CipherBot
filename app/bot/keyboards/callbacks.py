"""Strongly-typed CallbackData factories for CipherBot (all payloads <= 64 bytes)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class NoopCb(CallbackData, prefix="noop"):
    tag: str = "x"


class FsmCancelCb(CallbackData, prefix="fsm"):
    action: str = "cancel"


class TaskCb(CallbackData, prefix="task"):
    action: str = "view"  # view | add | toggle | delete | clear_done | manage_del
    id: int = 0
    page: int = 1


class InboxCb(CallbackData, prefix="inbox"):
    action: str = "page"  # page | add | to_task | delete
    id: int = 0
    page: int = 1


class FocusCb(CallbackData, prefix="focus"):
    action: str = "back"  # pick_dur | custom_dur | link_none | link_task_list | start_task | cancel | complete_task | back
    value: int = 0
    extra: int = 0


class ChallengeCb(CallbackData, prefix="ch"):
    action: str = "list"  # list | view | checkin | create_start | pick_type | pick_goal | join_prompt | support | finished_list | share
    id: int = 0
    extra: str = ""
    page: int = 1


class TemplateCb(CallbackData, prefix="tpl"):
    action: str = "list"  # list | view | apply | delete | save_tasks
    id: int = 0


class SettingsCb(CallbackData, prefix="set"):
    action: str = "menu"  # menu | tz_menu | tz_set | tz_custom | digest_toggle | digest_hours | digest_set | retro | templates | help
    value: str = ""
    onboarding: int = 0


class RetroCb(CallbackData, prefix="retro"):
    action: str = "open"  # open | answer | history
    id: int = 0
