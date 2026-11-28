from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.notifications.deliver import (
    SEND_INTERVAL_SECONDS,
    DeliverNotifications,
    DeliveryReport,
)
from ebuilder.application.ports.telegram import InvalidBotTokenError, TelegramApiError
from ebuilder.domain.billing.entities import Deposit, DepositId, DepositStatus, PaymentProvider
from ebuilder.domain.notifications.entities import (
    MAX_ATTEMPTS,
    Notification,
    NotificationId,
    NotificationStatus,
)
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import User
from ebuilder.presentation.telegram.platform.notifications import PlatformNotificationRenderer
from tests.fakes import FakeClock, FakeDatabase, FakeTelegramApi, FakeUnitOfWork

TOKEN = "123456:platform-token"


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def telegram() -> FakeTelegramApi:
    return FakeTelegramApi()


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def deliver(
    db: FakeDatabase, telegram: FakeTelegramApi, clock: FakeClock, sleeps: list[float]
) -> DeliverNotifications:
    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    return DeliverNotifications(
        FakeUnitOfWork(db),
        telegram,
        PlatformNotificationRenderer(),
        clock,
        token=TOKEN,
        batch_size=5,
        sleep=sleep,
    )


def credited(db: FakeDatabase, clock: FakeClock, user: User, uzs: int = 50_000) -> Notification:
    """Record a "balance credited" notification as settlement would, and credit the balance."""
    assert user.id
    d = Deposit(
        id=DepositId(uuid4()),
        user_id=user.id,
        provider=PaymentProvider.CHECKOUT,
        amount=Money.from_uzs(uzs),
        status=DepositStatus.SUCCEEDED,
        created_at=clock.now(),
        expires_at=clock.now() + timedelta(hours=1),
        paid_at=clock.now(),
    )
    n = Notification.deposit_credited(d, clock.now())
    n.id = NotificationId(len(db.state.notifications) + 1)
    db.state.notifications[n.id] = n
    db.state.balances[user.id] += d.amount.tiyin
    return n


def stored(db: FakeDatabase, n: Notification) -> Notification:
    assert n.id
    return db.state.notifications[n.id]


async def test_sends_localized_message_with_current_balance(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    uz, ru = db.add_user(101), db.add_user(102)
    ru.language = "ru"
    assert uz.id
    db.state.balances[uz.id] = Money.from_uzs(20_000).tiyin
    first = credited(db, clock, uz, 50_000)
    second = credited(db, clock, ru, 1_250)

    report = await deliver()

    assert report == DeliveryReport(sent=2)
    assert telegram.sent == [
        (
            TOKEN,
            101,
            "✅ Hisobingiz to'ldirildi: <b>+50 000 UZS</b>\n💰 Joriy balans: <b>70 000 UZS</b>",
        ),
        (TOKEN, 102, "✅ Баланс пополнен: <b>+1 250 UZS</b>\n💰 Текущий баланс: <b>1 250 UZS</b>"),
    ]
    for n in (first, second):
        assert stored(db, n).status is NotificationStatus.SENT
        assert stored(db, n).sent_at == clock.now()


async def test_each_notification_is_sent_once(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    credited(db, clock, db.add_user(101))
    await deliver()
    assert await deliver() == DeliveryReport()
    assert len(telegram.sent) == 1


async def test_blocked_user_is_not_retried(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    n = credited(db, clock, db.add_user(101))
    other = credited(db, clock, db.add_user(102))
    telegram.unreachable.add(101)

    assert await deliver() == DeliveryReport(sent=1, failed=1)
    assert stored(db, n).status is NotificationStatus.FAILED
    assert stored(db, n).last_error == "recipient_unavailable"
    assert stored(db, other).status is NotificationStatus.SENT
    clock.current += timedelta(days=1)
    assert await deliver() == DeliveryReport()


async def test_transient_failure_is_retried_later(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    n = credited(db, clock, db.add_user(101))
    telegram.send_errors.append(TelegramApiError("sendMessage: 502 Bad Gateway"))

    assert await deliver() == DeliveryReport(retrying=1)
    assert stored(db, n).next_attempt_at == clock.now() + timedelta(minutes=1)
    assert await deliver() == DeliveryReport()  # not due yet

    clock.current += timedelta(minutes=1)
    assert await deliver() == DeliveryReport(sent=1)
    assert stored(db, n).attempts == 2
    assert len(telegram.sent) == 1


async def test_rate_limit_stops_the_batch(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    first = credited(db, clock, db.add_user(101))
    second = credited(db, clock, db.add_user(102))
    telegram.send_errors.append(TelegramApiError("Too Many Requests", retry_after=30))

    assert await deliver() == DeliveryReport(retrying=1, throttled=True)
    assert stored(db, first).next_attempt_at == clock.now() + timedelta(seconds=60)
    assert stored(db, second).status is NotificationStatus.PENDING  # untouched
    assert stored(db, second).attempts == 0
    assert telegram.sent == []


async def test_rejected_platform_token_keeps_retrying(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    n = credited(db, clock, db.add_user(101))
    telegram.send_errors.append(InvalidBotTokenError("Telegram rejected the token"))
    assert await deliver() == DeliveryReport(retrying=1)
    assert stored(db, n).last_error == "platform_token_rejected"


async def test_gives_up_after_the_last_attempt(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    n = credited(db, clock, db.add_user(101))
    telegram.send_errors.extend(TelegramApiError("down") for _ in range(MAX_ATTEMPTS))
    for _ in range(MAX_ATTEMPTS):
        await deliver()
        clock.current += timedelta(hours=1)
    assert stored(db, n).status is NotificationStatus.FAILED
    assert stored(db, n).attempts == MAX_ATTEMPTS
    assert await deliver() == DeliveryReport()


async def test_rate_limit_on_the_last_attempt_gives_up(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, deliver: DeliverNotifications
) -> None:
    n = credited(db, clock, db.add_user(101))
    stored(db, n).attempts = MAX_ATTEMPTS - 1
    telegram.send_errors.append(TelegramApiError("Too Many Requests", retry_after=5))
    assert await deliver() == DeliveryReport(failed=1)
    assert stored(db, n).status is NotificationStatus.FAILED


async def test_batches_are_bounded_and_paced(
    db: FakeDatabase,
    clock: FakeClock,
    telegram: FakeTelegramApi,
    deliver: DeliverNotifications,
    sleeps: list[float],
) -> None:
    for user in range(7):
        credited(db, clock, db.add_user(100 + user))
    assert await deliver() == DeliveryReport(sent=5)
    assert sleeps == [SEND_INTERVAL_SECONDS] * 4
    assert await deliver() == DeliveryReport(sent=2)
    assert [chat for _, chat, _ in telegram.sent] == list(range(100, 107))  # oldest first
