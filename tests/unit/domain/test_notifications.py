from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ebuilder.domain.billing.entities import Deposit, DepositId, DepositStatus, PaymentProvider
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.notifications.entities import (
    MAX_ATTEMPTS,
    Notification,
    NotificationKind,
    NotificationStatus,
)
from ebuilder.domain.shared.errors import InvalidStateTransitionError, ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserId

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def deposit(provider: PaymentProvider = PaymentProvider.CHECKOUT) -> Deposit:
    return Deposit(
        id=DepositId(uuid4()),
        user_id=UserId(7),
        provider=provider,
        amount=Money.from_uzs(50_000),
        status=DepositStatus.SUCCEEDED,
        created_at=NOW,
        expires_at=NOW + timedelta(hours=1),
        paid_at=NOW,
    )


def pending() -> Notification:
    return Notification.deposit_credited(deposit(), NOW)


def test_deposit_credited_records_the_credit_and_is_keyed_by_deposit() -> None:
    d = deposit(PaymentProvider.HUMO)
    n = Notification.deposit_credited(d, NOW)
    assert (n.user_id, n.kind, n.status) == (
        UserId(7),
        NotificationKind.DEPOSIT_CREDITED,
        NotificationStatus.PENDING,
    )
    assert n.dedupe_key == f"deposit:{d.id}"
    assert n.payload == {"amount": 5_000_000, "provider": "humo"}
    assert n.next_attempt_at == NOW
    assert n.attempts == 0


@pytest.mark.parametrize("key", ["", "k" * 129])
def test_dedupe_key_is_bounded(key: str) -> None:
    with pytest.raises(ValidationError):
        Notification(
            user_id=UserId(1),
            kind=NotificationKind.DEPOSIT_CREDITED,
            dedupe_key=key,
            payload={},
            next_attempt_at=NOW,
        )


def test_naive_schedule_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Notification(
            user_id=UserId(1),
            kind=NotificationKind.DEPOSIT_CREDITED,
            dedupe_key="k",
            payload={},
            next_attempt_at=NOW.replace(tzinfo=None),
        )


def test_mark_sent() -> None:
    n = pending()
    n.retry_later(NOW, "telegram_error")
    n.mark_sent(NOW)
    assert (n.status, n.sent_at, n.attempts) == (NotificationStatus.SENT, NOW, 2)
    assert n.last_error is None


def test_give_up_is_final() -> None:
    n = pending()
    n.give_up("recipient_unavailable" + "x" * 300)
    assert n.status is NotificationStatus.FAILED
    assert n.last_error is not None
    assert len(n.last_error) == 200
    for action in (
        lambda: n.mark_sent(NOW),
        lambda: n.retry_later(NOW, "x"),
        lambda: n.give_up("x"),
    ):
        with pytest.raises(InvalidStateTransitionError):
            action()


def test_retries_back_off_exponentially_up_to_an_hour() -> None:
    n = pending()
    delays = []
    for _ in range(MAX_ATTEMPTS - 1):
        assert n.retry_later(NOW, "telegram_error")
        delays.append(n.next_attempt_at - NOW)
    assert delays == [timedelta(minutes=2**i) for i in range(6)] + [timedelta(hours=1)]
    assert n.status is NotificationStatus.PENDING
    assert n.last_error == "telegram_error"


def test_gives_up_after_max_attempts() -> None:
    n = pending()
    for _ in range(MAX_ATTEMPTS - 1):
        n.retry_later(NOW, "telegram_error")
    assert not n.retry_later(NOW, "telegram_error")
    assert n.status is NotificationStatus.FAILED
    assert n.attempts == MAX_ATTEMPTS


def test_retry_after_from_telegram_is_respected() -> None:
    n = pending()
    n.retry_later(NOW, "rate_limited", not_before=timedelta(minutes=5))
    assert n.next_attempt_at == NOW + timedelta(minutes=5)
    n.retry_later(NOW, "rate_limited", not_before=timedelta(seconds=1))
    assert n.next_attempt_at == NOW + timedelta(minutes=2)  # backoff wins when longer


def test_bot_suspended_is_keyed_by_the_period_that_ended() -> None:
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=UserId(3),
        telegram_bot_id=5,
        username="shop_bot",
        template_code="feedback",
        token_ciphertext=b"x",
        token_fingerprint="f" * 16,
        webhook_id="w" * 24,
        status=BotStatus.SUSPENDED,
        paid_until=NOW,
    )
    n = Notification.bot_suspended(bot, NOW)
    assert (n.user_id, n.kind) == (UserId(3), NotificationKind.BOT_SUSPENDED)
    assert n.dedupe_key == f"bot_suspended:{bot.id}:{NOW.isoformat()}"
    assert n.payload == {"username": "shop_bot", "paid_until": NOW.isoformat()}
    bot.paid_until = NOW + timedelta(days=30)
    assert Notification.bot_suspended(bot, NOW).dedupe_key != n.dedupe_key


def test_daily_summary_is_keyed_by_day() -> None:
    n = Notification.daily_summary(UserId(1), NOW.date(), {"active": 3}, NOW)
    assert n.kind is NotificationKind.DAILY_SUMMARY
    assert n.dedupe_key == "daily_summary:2026-11-28"
    assert n.payload == {"day": "2026-11-28", "active": 3}
