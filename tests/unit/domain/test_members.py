from __future__ import annotations

from uuid import uuid4

import pytest

from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.tenants.members import TenantMember, parse_referrer, referral_payload


@pytest.mark.parametrize(
    ("payload", "expected"),
    [
        ("ref_123", 123),
        (" ref_123 ", 123),
        (None, None),
        ("", None),
        ("ref_", None),
        ("ref_abc", None),
        ("ref_-5", None),
        ("ref_0", None),
        ("ref_42", None),  # self-referral
        ("REF_123", None),
        ("ref_1234567890123456", None),  # absurdly long id
        ("promo_123", None),
    ],
)
def test_parse_referrer(payload: str | None, expected: int | None) -> None:
    assert parse_referrer(payload, joining_user_id=42) == expected


def test_payload_round_trip() -> None:
    assert parse_referrer(referral_payload(777), joining_user_id=1) == 777


def test_member_cannot_refer_themselves() -> None:
    with pytest.raises(ValidationError):
        TenantMember(
            bot_id=BotId(uuid4()), telegram_user_id=5, first_name="A", referrer_telegram_id=5
        )
