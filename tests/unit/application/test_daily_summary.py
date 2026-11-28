from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ebuilder.application.notifications.daily_summary import QueueDailySummary
from ebuilder.domain.billing.entities import Deposit, DepositId, DepositStatus, PaymentProvider
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.notifications.entities import NotificationKind
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import TelegramUserId
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork

ADMIN = TelegramUserId(6586600123)
# 04:00 UTC is 09:00 in Tashkent, when the job runs.
NOW = datetime(2026, 11, 28, 4, 0, tzinfo=UTC)


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock(NOW)


def bot(db: FakeDatabase, n: int, status: BotStatus, paid_until: datetime) -> None:
    owner = db.add_user(telegram_id=100 + n)
    assert owner.id
    b = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=500 + n,
        username=f"shop{n}_bot",
        template_code="feedback",
        token_ciphertext=b"x",
        token_fingerprint="f" * 16,
        webhook_id=f"{n:024d}",
        status=status,
        paid_until=paid_until,
    )
    db.state.bots[b.id] = b


def paid(db: FakeDatabase, uzs: int, at: datetime) -> None:
    user = next(iter(db.state.users.values()))
    assert user.id
    d = Deposit(
        id=DepositId(uuid4()),
        user_id=user.id,
        provider=PaymentProvider.HUMO,
        amount=Money.from_uzs(uzs),
        status=DepositStatus.SUCCEEDED,
        created_at=at,
        expires_at=at + timedelta(hours=1),
        paid_at=at,
    )
    db.state.deposits[d.id] = d


async def test_summary_reports_the_last_day(db: FakeDatabase, clock: FakeClock) -> None:
    admin = db.add_user(telegram_id=ADMIN)
    bot(db, 1, BotStatus.ACTIVE, NOW + timedelta(days=10))
    bot(db, 2, BotStatus.ACTIVE, NOW + timedelta(days=2))  # expiring soon
    bot(db, 3, BotStatus.SUSPENDED, NOW - timedelta(hours=2))  # ended today
    bot(db, 4, BotStatus.SUSPENDED, NOW - timedelta(hours=20))  # ended today, earlier
    bot(db, 5, BotStatus.SUSPENDED, NOW - timedelta(days=3))  # outside the window
    paid(db, 50_000, NOW - timedelta(hours=1))
    paid(db, 25_000, NOW - timedelta(hours=23))
    paid(db, 99_000, NOW - timedelta(days=2))  # outside the window

    assert await QueueDailySummary(FakeUnitOfWork(db), clock, admin=ADMIN)()

    [n] = db.state.notifications.values()
    assert (n.user_id, n.kind) == (admin.id, NotificationKind.DAILY_SUMMARY)
    assert n.dedupe_key == "daily_summary:2026-11-28"
    assert n.payload == {
        "day": "2026-11-28",
        "active": 2,
        "expiring_soon": 1,
        "ended": 2,
        "ended_usernames": "shop3_bot shop4_bot",
        "deposits": 2,
        "revenue": Money.from_uzs(75_000).tiyin,
    }


async def test_summary_is_queued_once_per_day(db: FakeDatabase, clock: FakeClock) -> None:
    db.add_user(telegram_id=ADMIN)
    summary = QueueDailySummary(FakeUnitOfWork(db), clock, admin=ADMIN)
    assert await summary()
    assert not await summary()
    clock.current += timedelta(days=1)
    assert await summary()
    assert len(db.state.notifications) == 2


async def test_no_admin_configured(db: FakeDatabase, clock: FakeClock) -> None:
    assert not await QueueDailySummary(FakeUnitOfWork(db), clock, admin=None)()
    assert db.state.notifications == {}


async def test_admin_who_never_started_the_bot(db: FakeDatabase, clock: FakeClock) -> None:
    db.add_user(telegram_id=42)
    assert not await QueueDailySummary(FakeUnitOfWork(db), clock, admin=ADMIN)()
    assert db.state.notifications == {}
