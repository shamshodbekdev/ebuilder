"""What a feedback message may contain, and how it is shown to the bot owner.

The owner sees each message once, with a header naming the sender. Text is re-sent with the
header prepended; media is copied with the header prepended to its caption. Both keep the
sender's formatting through aiogram's ``html_text``, which escapes the user's text.
"""

from __future__ import annotations

from enum import StrEnum
from html import escape
from typing import TYPE_CHECKING

from aiogram.enums import ContentType, ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramNotFound

if TYPE_CHECKING:
    from aiogram import Bot
    from aiogram.types import Message, User

# Telegram allows 4096 characters of text and 1024 of caption; the rest is header headroom.
MAX_TEXT = 3800
MAX_CAPTION = 800

_CAPTIONED = frozenset(
    {
        ContentType.PHOTO,
        ContentType.VIDEO,
        ContentType.DOCUMENT,
        ContentType.AUDIO,
        ContentType.VOICE,
        ContentType.ANIMATION,
    }
)
# Characters that render as nothing. Spammers use them (notably the Hangul filler) to send
# "blank" messages that Telegram itself does not reject as empty.
_INVISIBLE = dict.fromkeys(
    (
        0x00AD,  # soft hyphen
        0x115F,  # Hangul choseong filler
        0x1160,  # Hangul jungseong filler
        0x200B,  # zero-width space
        0x200C,  # zero-width non-joiner
        0x200D,  # zero-width joiner
        0x200E,  # left-to-right mark
        0x200F,  # right-to-left mark
        0x2060,  # word joiner
        0x2800,  # braille blank
        0x3164,  # Hangul filler
        0xFEFF,  # zero-width no-break space
    )
)

# The owner blocked the bot, never started it, or Telegram refused the copy.
RELAY_ERRORS = (TelegramForbiddenError, TelegramNotFound, TelegramBadRequest)


class Rejection(StrEnum):
    EMPTY = "error.empty"
    TOO_LONG = "error.too_long"
    UNSUPPORTED = "error.unsupported"


def _blank(text: str) -> bool:
    return not text.translate(_INVISIBLE).strip()


def check(message: Message) -> Rejection | None:
    """Why this message cannot be relayed, or None if it can."""
    if message.text is not None:
        if _blank(message.text):
            return Rejection.EMPTY
        return Rejection.TOO_LONG if len(message.text) > MAX_TEXT else None
    if message.content_type not in _CAPTIONED:
        return Rejection.UNSUPPORTED  # stickers, polls, locations, contacts, video notes...
    if message.caption is not None and len(message.caption) > MAX_CAPTION:
        return Rejection.TOO_LONG
    return None


def sender_header(user: User) -> str:
    """Language-neutral: the owner's language is not known when relaying."""
    name = escape(user.full_name or "-")
    header = f'📩 <a href="tg://user?id={user.id}">{name}</a>'
    if user.username:
        header += f" @{escape(user.username)}"
    return f"{header} · <code>{user.id}</code>"


async def relay_to_owner(bot: Bot, owner_chat_id: int, message: Message) -> int:
    """Send the message to the owner; returns the owner-side message id replies refer to."""
    assert message.from_user is not None
    header = sender_header(message.from_user)
    body = message.html_text if (message.text or message.caption) else ""
    combined = f"{header}\n\n{body}" if body else header
    if message.text is not None:
        sent = await bot.send_message(
            owner_chat_id, combined, parse_mode=ParseMode.HTML, disable_web_page_preview=True
        )
        return sent.message_id
    copied = await bot.copy_message(
        owner_chat_id,
        from_chat_id=message.chat.id,
        message_id=message.message_id,
        caption=combined,
        parse_mode=ParseMode.HTML,
    )
    return copied.message_id
