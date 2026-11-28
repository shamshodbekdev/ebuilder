"""Helpers shared by tenant templates."""

from __future__ import annotations

from html import escape
from typing import Any

from aiogram.exceptions import TelegramForbiddenError, TelegramNotFound
from aiogram.types import KeyboardButton, ReplyKeyboardMarkup

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.tenants.members import member_language


def language_of(language_code: str | None) -> str:
    return member_language(language_code)


def translate(table: dict[str, dict[str, str]], lang: str, key: str, **values: Any) -> str:
    """Look up ``key`` (falling back to Uzbek) and HTML-escape interpolated values."""
    template = table.get(lang, table["uz"]).get(key) or table["uz"][key]
    return template.format(**{k: escape(str(v)) for k, v in values.items()})


def labels(table: dict[str, dict[str, str]], key: str) -> set[str]:
    return {texts[key] for texts in table.values() if key in texts}


def is_owner(tenant: TenantBot, telegram_user_id: int | None) -> bool:
    return telegram_user_id is not None and telegram_user_id == tenant.owner_telegram_id


def reply_keyboard(rows: list[list[str]]) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[KeyboardButton(text=label) for label in row] for row in rows],
        resize_keyboard=True,
    )


# A tenant end user may have blocked the bot; never let that break the current handler.
UNREACHABLE = (TelegramForbiddenError, TelegramNotFound)
