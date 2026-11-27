from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class CreateBotFlow(StatesGroup):
    waiting_token = State()  # data: template, plan


class TopupFlow(StatesGroup):
    waiting_amount = State()  # data: provider
