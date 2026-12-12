"""FSM state groups for CipherBot interactive flows."""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class TaskStates(StatesGroup):
    waiting_for_text = State()


class InboxStates(StatesGroup):
    waiting_for_text = State()


class FocusStates(StatesGroup):
    waiting_for_custom_minutes = State()


class SettingsStates(StatesGroup):
    waiting_for_custom_timezone = State()


class ChallengeStates(StatesGroup):
    waiting_for_title = State()
    waiting_for_duration = State()
    waiting_for_target = State()
    waiting_for_invite_code = State()


class TemplateStates(StatesGroup):
    waiting_for_title = State()


class RetroStates(StatesGroup):
    waiting_for_reflection = State()
