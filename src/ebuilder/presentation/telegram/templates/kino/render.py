"""Rendering helpers shared by the viewer and admin sides of the movie-code template."""

from __future__ import annotations

import re
from typing import TYPE_CHECKING

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    MAX_PRICE,
    MIN_PRICE,
    MediaKind,
    format_access_code,
    validate_price,
)
from ebuilder.presentation.telegram.templates.common import translate
from ebuilder.presentation.telegram.templates.kino.callbacks import WatchCb
from ebuilder.presentation.telegram.templates.kino.texts import TEXTS

if TYPE_CHECKING:
    from aiogram import Bot

    from ebuilder.domain.tenants.movies import Movie

_AMOUNT = re.compile(r"^\d{1,9}$")


def t(lang: str, key: str, **values: object) -> str:
    return translate(TEXTS, lang, key, **values)


def price_label(lang: str, price: Money | None) -> str:
    return price.format_uzs() if price is not None else t(lang, "free")


def parse_price(text: str | None) -> Money:
    """A typed price in whole UZS ("15 000", "15000"); raises ``ValidationError``."""
    digits = re.sub(r"[\s.,']", "", text or "")
    if not _AMOUNT.match(digits):
        raise ValidationError("not a number")
    price = Money.from_uzs(int(digits))
    validate_price(price)
    return price


def price_bounds() -> dict[str, str]:
    return {"min": MIN_PRICE.format_uzs(), "max": MAX_PRICE.format_uzs()}


async def send_movie(bot: Bot, chat_id: int, movie: Movie, lang: str) -> None:
    """Send the file itself. protect_content stops forwarding and saving in Telegram clients."""
    caption = t(lang, "movie.caption", title=movie.title, code=movie.code)
    if movie.media_kind is MediaKind.VIDEO:
        await bot.send_video(chat_id, movie.file_id, caption=caption, protect_content=True)
    else:
        await bot.send_document(chat_id, movie.file_id, caption=caption, protect_content=True)


def code_message(lang: str, title: str, code: str) -> tuple[str, InlineKeyboardMarkup]:
    text = t(lang, "purchase.paid", title=title, code=format_access_code(code))
    markup = InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text=t(lang, "watch"), callback_data=WatchCb(code=code).pack())]
        ]
    )
    return text, markup
