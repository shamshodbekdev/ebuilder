from __future__ import annotations

from datetime import UTC, datetime

import pytest

from ebuilder.domain.notifications.entities import Notification, NotificationKind
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserId
from ebuilder.presentation.telegram.platform.notifications import PlatformNotificationRenderer
from ebuilder.presentation.telegram.platform.texts import TEXTS

NOW = datetime(2026, 11, 28, tzinfo=UTC)


def notification(kind: NotificationKind, **payload: str | int) -> Notification:
    return Notification(
        user_id=UserId(1), kind=kind, dedupe_key="k", payload=payload, next_attempt_at=NOW
    )


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        ("uz", "✅ Hisobingiz to'ldirildi: <b>+1 250.50 UZS</b>\n💰 Joriy balans: <b>99 UZS</b>"),
        ("ru", "✅ Баланс пополнен: <b>+1 250.50 UZS</b>\n💰 Текущий баланс: <b>99 UZS</b>"),
        ("en", "✅ Hisobingiz to'ldirildi: <b>+1 250.50 UZS</b>\n💰 Joriy balans: <b>99 UZS</b>"),
    ],
)
def test_deposit_credited(language: str, expected: str) -> None:
    text = PlatformNotificationRenderer().render(
        notification(NotificationKind.DEPOSIT_CREDITED, amount=125_050, provider="checkout"),
        language=language,
        balance=Money.from_uzs(99),
    )
    assert text == expected


def test_every_kind_is_translated() -> None:
    for kind in NotificationKind:
        for language, texts in TEXTS.items():
            assert f"notify.{kind.value}" in texts, (kind, language)
