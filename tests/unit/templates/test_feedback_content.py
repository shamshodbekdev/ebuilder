from __future__ import annotations

from typing import Any

import pytest
from aiogram.types import Message, User

from ebuilder.presentation.telegram.templates.feedback.content import (
    MAX_CAPTION,
    MAX_TEXT,
    Rejection,
    check,
    sender_header,
)

PHOTO = [{"file_id": "p", "file_unique_id": "u", "width": 1, "height": 1}]


def message(**content: Any) -> Message:
    return Message.model_validate(
        {"message_id": 1, "date": 0, "chat": {"id": 7, "type": "private"}, **content}
    )


@pytest.mark.parametrize(
    "content",
    [
        {"text": "Salom"},
        {"text": "x" * MAX_TEXT},
        {"photo": PHOTO},
        {"photo": PHOTO, "caption": "c" * MAX_CAPTION},
        {"voice": {"file_id": "v", "file_unique_id": "u", "duration": 3}},
        {"document": {"file_id": "d", "file_unique_id": "u"}},
    ],
)
def test_accepted_content(content: dict[str, Any]) -> None:
    assert check(message(**content)) is None


@pytest.mark.parametrize(
    "text",
    [
        "   ",
        "\n\t",
        "\u3164",  # Hangul filler: Telegram shows it as an empty message
        "\u200b\u200b",
        " \u2800 \ufeff ",
    ],
)
def test_blank_text_is_empty(text: str) -> None:
    assert check(message(text=text)) is Rejection.EMPTY


def test_too_long() -> None:
    assert check(message(text="x" * (MAX_TEXT + 1))) is Rejection.TOO_LONG
    assert check(message(photo=PHOTO, caption="c" * (MAX_CAPTION + 1))) is Rejection.TOO_LONG


@pytest.mark.parametrize(
    "content",
    [
        {
            "sticker": {
                "file_id": "s",
                "file_unique_id": "u",
                "type": "regular",
                "width": 1,
                "height": 1,
                "is_animated": False,
                "is_video": False,
            }
        },
        {"location": {"latitude": 41.3, "longitude": 69.2}},
        {"contact": {"phone_number": "+998901234567", "first_name": "A"}},
    ],
)
def test_unsupported_content(content: dict[str, Any]) -> None:
    assert check(message(**content)) is Rejection.UNSUPPORTED


def test_sender_header_escapes_names() -> None:
    user = User(id=7, is_bot=False, first_name="<b>Evil</b>", last_name="&", username="evil_1")
    header = sender_header(user)
    assert "&lt;b&gt;Evil&lt;/b&gt; &amp;" in header
    assert 'href="tg://user?id=7"' in header
    assert "@evil_1" in header
    assert "<code>7</code>" in header
