from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.bots.expiry import SuspendExpiredBots, SuspensionReport
from ebuilder.application.ports.telegram import InvalidBotTokenError, TelegramApiError
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.notifications.entities import NotificationKind
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeClock, FakeDatabase, FakeTelegramApi, FakeUnitOfWork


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
def cipher() -> AesGcmTokenCipher:
    return AesGcmTokenCipher(b"c" * 32)


@pytest.fixture
def suspend(
    db: FakeDatabase, telegram: FakeTelegramApi, cipher: AesGcmTokenCipher, clock: FakeClock
) -> SuspendExpiredBots:
    return SuspendExpiredBots(FakeUnitOfWork(db), telegram, cipher, clock, batch_size=2)


def add_bot(
    db: FakeDatabase,
    clock: FakeClock,
    cipher: AesGcmTokenCipher,
    n: int,
    *,
    paid_for: timedelta = -timedelta(minutes=1),
    status: BotStatus = BotStatus.ACTIVE,
) -> Bot:
    owner = db.add_user(telegram_id=1000 + n)
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=500 + n,
        username=f"shop{n}_bot",
        template_code="feedback",
        token_ciphertext=cipher.encrypt(token(n)),
        token_fingerprint="f" * 16,
        webhook_id=f"{n:024d}",
        status=status,
        paid_until=clock.now() + paid_for,
    )
    db.state.bots[bot.id] = bot
    return bot


def token(n: int) -> str:
    return f"{500 + n}:{'A' * 35}"


async def test_expired_bots_are_suspended_and_owners_notified(
    db: FakeDatabase,
    clock: FakeClock,
    cipher: AesGcmTokenCipher,
    telegram: FakeTelegramApi,
    suspend: SuspendExpiredBots,
) -> None:
    expired = add_bot(db, clock, cipher, 1)
    report = await suspend()

    assert report == SuspensionReport(suspended=1, webhooks_removed=1)
    assert db.state.bots[expired.id].status is BotStatus.SUSPENDED
    assert telegram.deleted == [token(1)]
    assert telegram.dropped_pending == [True]
    [n] = db.state.notifications.values()
    assert (n.user_id, n.kind) == (expired.owner_id, NotificationKind.BOT_SUSPENDED)
    assert n.payload == {"username": "shop1_bot", "paid_until": expired.paid_until.isoformat()}


async def test_only_active_expired_bots_are_touched(
    db: FakeDatabase,
    clock: FakeClock,
    cipher: AesGcmTokenCipher,
    telegram: FakeTelegramApi,
    suspend: SuspendExpiredBots,
) -> None:
    paid = add_bot(db, clock, cipher, 1, paid_for=timedelta(seconds=1))
    others = [
        add_bot(db, clock, cipher, 2 + i, status=status)
        for i, status in enumerate(
            (BotStatus.PENDING, BotStatus.DISABLED, BotStatus.DELETED, BotStatus.SUSPENDED)
        )
    ]
    assert await suspend() == SuspensionReport()
    assert db.state.bots[paid.id].status is BotStatus.ACTIVE
    assert [db.state.bots[b.id].status for b in others] == [b.status for b in others]
    assert telegram.deleted == []
    assert db.state.notifications == {}


async def test_expiry_is_exact_to_the_second(
    db: FakeDatabase, clock: FakeClock, cipher: AesGcmTokenCipher, suspend: SuspendExpiredBots
) -> None:
    bot = add_bot(db, clock, cipher, 1, paid_for=timedelta(0))  # paid_until == now
    assert (await suspend()).suspended == 1
    assert db.state.bots[bot.id].status is BotStatus.SUSPENDED


async def test_rerun_is_a_no_op(
    db: FakeDatabase,
    clock: FakeClock,
    cipher: AesGcmTokenCipher,
    telegram: FakeTelegramApi,
    suspend: SuspendExpiredBots,
) -> None:
    add_bot(db, clock, cipher, 1)
    await suspend()
    assert await suspend() == SuspensionReport()
    assert len(telegram.deleted) == 1
    assert len(db.state.notifications) == 1


async def test_next_expiry_after_a_renewal_is_reported_again(
    db: FakeDatabase, clock: FakeClock, cipher: AesGcmTokenCipher, suspend: SuspendExpiredBots
) -> None:
    bot = add_bot(db, clock, cipher, 1)
    await suspend()
    db.state.bots[bot.id].extend(timedelta(days=30), clock.now())
    clock.current += timedelta(days=31)
    await suspend()
    keys = sorted(n.dedupe_key for n in db.state.notifications.values())
    assert len(keys) == 2
    assert keys[0] != keys[1]


async def test_backlog_larger_than_a_batch_is_cleared(
    db: FakeDatabase, clock: FakeClock, cipher: AesGcmTokenCipher, suspend: SuspendExpiredBots
) -> None:
    bots = [add_bot(db, clock, cipher, n, paid_for=-timedelta(hours=n)) for n in range(5)]
    assert await suspend() == SuspensionReport(suspended=5, webhooks_removed=5)
    assert all(db.state.bots[b.id].status is BotStatus.SUSPENDED for b in bots)


@pytest.mark.parametrize(
    "error", [TelegramApiError("down"), InvalidBotTokenError("revoked")], ids=["outage", "revoked"]
)
async def test_webhook_failures_do_not_undo_the_suspension(
    db: FakeDatabase,
    clock: FakeClock,
    cipher: AesGcmTokenCipher,
    telegram: FakeTelegramApi,
    suspend: SuspendExpiredBots,
    error: Exception,
) -> None:
    failing, fine = add_bot(db, clock, cipher, 1), add_bot(db, clock, cipher, 2)
    telegram.delete_errors[token(1)] = error
    assert await suspend() == SuspensionReport(suspended=2, webhooks_removed=1)
    assert db.state.bots[failing.id].status is BotStatus.SUSPENDED
    assert db.state.bots[fine.id].status is BotStatus.SUSPENDED
    assert len(db.state.notifications) == 2


async def test_undecryptable_token_still_suspends(
    db: FakeDatabase, clock: FakeClock, cipher: AesGcmTokenCipher, telegram: FakeTelegramApi
) -> None:
    bot = add_bot(db, clock, cipher, 1)
    other_key = AesGcmTokenCipher(b"x" * 32)
    report = await SuspendExpiredBots(FakeUnitOfWork(db), telegram, other_key, clock)()
    assert report == SuspensionReport(suspended=1, webhooks_removed=0)
    assert db.state.bots[bot.id].status is BotStatus.SUSPENDED
