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


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "uz",
            "⏸ <b>@shop_bot</b> to'xtatildi: obuna muddati 28.11.2026 05:00 da tugadi.\n\n"
            "Bot sozlamalari va ma'lumotlari saqlanadi. Qayta ishga tushirish uchun "
            "«📋 Botlarim» bo'limida «🔄 uzaytirish» tugmasini bosing.",
        ),
        (
            "ru",
            "⏸ <b>@shop_bot</b> приостановлен: подписка закончилась 28.11.2026 05:00.\n\n"
            "Настройки и данные бота сохранены. Чтобы снова запустить бота, нажмите "
            "«🔄 Продлить» в разделе «📋 Мои боты».",
        ),
    ],
)
def test_bot_suspended_in_tashkent_time(language: str, expected: str) -> None:
    text = PlatformNotificationRenderer().render(
        notification(
            NotificationKind.BOT_SUSPENDED,
            username="shop_bot",
            paid_until="2026-11-28T00:00:00+00:00",
        ),
        language=language,
        balance=Money(0),
    )
    assert text == expected


def summary(**overrides: str | int) -> Notification:
    payload: dict[str, str | int] = {
        "day": "2026-11-28",
        "active": 12,
        "expiring_soon": 3,
        "ended": 2,
        "ended_usernames": "a_bot b_bot",
        "deposits": 4,
        "revenue": 17_500_000,
    }
    return notification(NotificationKind.DAILY_SUMMARY, **{**payload, **overrides})


def test_daily_summary() -> None:
    text = PlatformNotificationRenderer().render(summary(), language="uz", balance=Money(0))
    assert text == (
        "📊 <b>Kunlik hisobot · 28.11.2026</b>\n\n"
        "🤖 Faol botlar: <b>12</b>\n"
        "⏳ 3 kun ichida tugaydi: <b>3</b>\n"
        "⏸ So'nggi 24 soatda to'xtatildi: <b>2</b>\n@a_bot, @b_bot\n\n"
        "💰 To'lovlar (24 soat): <b>4</b> ta, <b>175 000 UZS</b>"
    )


def test_daily_summary_in_russian_marks_a_truncated_list() -> None:
    text = PlatformNotificationRenderer().render(summary(ended=15), language="ru", balance=Money(0))
    assert "Приостановлено за 24 часа: <b>15</b>\n@a_bot, @b_bot…\n" in text


def test_daily_summary_without_suspensions_has_no_list() -> None:
    text = PlatformNotificationRenderer().render(
        summary(ended=0, ended_usernames=""), language="uz", balance=Money(0)
    )
    assert "to'xtatildi: <b>0</b>\n\n💰" in text
