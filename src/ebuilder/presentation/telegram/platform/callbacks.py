"""Callback data. Only codes and ids travel through Telegram, never prices or amounts: every
value is re-validated server-side (ANALYSIS.md §3.1, item 3)."""

from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class TemplateCb(CallbackData, prefix="tpl"):
    code: str


class PlanCb(CallbackData, prefix="plan"):
    template: str
    plan: str


class RenewCb(CallbackData, prefix="renew"):
    bot: str  # bot UUID; ownership is re-checked server-side


class RenewPlanCb(CallbackData, prefix="rplan"):
    bot: str
    plan: str


class TopupCb(CallbackData, prefix="topup"):
    provider: str


class LanguageCb(CallbackData, prefix="lang"):
    code: str
