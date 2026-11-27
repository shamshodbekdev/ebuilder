from __future__ import annotations

from datetime import timedelta

import pytest

from ebuilder.application.payments import policy
from ebuilder.application.payments.create_humo_deposit import (
    CreateHumoDeposit,
    CreateHumoDepositCommand,
    HumoAmountsExhaustedError,
    HumoTransferTarget,
)
from ebuilder.application.payments.match_humo_payment import (
    HumoPaymentReceived,
    MatchHumoPayment,
    MatchOutcome,
)
from ebuilder.application.payments.policy import DepositAmountOutOfRangeError
from ebuilder.domain.billing.entities import DepositStatus
from ebuilder.domain.shared.money import Money
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork

TTL = timedelta(minutes=15)
GRACE = timedelta(minutes=30)
TARGET = HumoTransferTarget(card_number="9860123412341234", card_holder="SHAMSHODBEK")


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def create(db: FakeDatabase, clock: FakeClock) -> CreateHumoDeposit:
    return CreateHumoDeposit(FakeUnitOfWork(db), clock, TARGET, ttl=TTL, late_payment_grace=GRACE)


@pytest.fixture
def match(db: FakeDatabase, clock: FakeClock) -> MatchHumoPayment:
    return MatchHumoPayment(FakeUnitOfWork(db), clock)


def test_unique_amount_adds_small_whole_uzs_tail() -> None:
    base = Money.from_uzs(50_000)
    for _ in range(500):
        amount = policy.humo_unique_amount(base)
        tail = amount.tiyin - base.tiyin
        assert 100 <= tail <= 999 * 100
        assert tail % 100 == 0


async def test_create_returns_transfer_instructions(
    db: FakeDatabase, create: CreateHumoDeposit, clock: FakeClock
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(50_000)))
    assert created.card_number == TARGET.card_number
    assert Money.from_uzs(50_001) <= created.amount_to_pay <= Money.from_uzs(50_999)
    assert created.expires_at == clock.now() + TTL


async def test_amount_collisions_are_retried(
    db: FakeDatabase, create: CreateHumoDeposit, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = db.add_user()
    assert user.id
    tails = iter([7, 7, 7, 8])
    monkeypatch.setattr(policy.secrets, "randbelow", lambda _: next(tails) - 1)
    first = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(10_000)))
    second = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(10_000)))
    assert first.amount_to_pay == Money.from_uzs(10_007)
    assert second.amount_to_pay == Money.from_uzs(10_008)


async def test_allocation_gives_up_when_exhausted(
    db: FakeDatabase, create: CreateHumoDeposit, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = db.add_user()
    assert user.id
    monkeypatch.setattr(policy.secrets, "randbelow", lambda _: 0)
    await create(CreateHumoDepositCommand(user.id, Money.from_uzs(10_000)))
    with pytest.raises(HumoAmountsExhaustedError):
        await create(CreateHumoDepositCommand(user.id, Money.from_uzs(10_000)))


async def test_stale_deposits_release_their_amount(
    db: FakeDatabase, create: CreateHumoDeposit, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = db.add_user()
    assert user.id
    monkeypatch.setattr(policy.secrets, "randbelow", lambda _: 0)
    old = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(10_000)))
    clock.current += TTL + GRACE + timedelta(seconds=1)
    new = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(10_000)))
    assert new.amount_to_pay == old.amount_to_pay
    assert db.state.deposits[old.deposit_id].status is DepositStatus.EXPIRED


async def test_limits(db: FakeDatabase, create: CreateHumoDeposit) -> None:
    user = db.add_user()
    assert user.id
    with pytest.raises(DepositAmountOutOfRangeError):
        await create(CreateHumoDepositCommand(user.id, Money.from_uzs(500)))


async def test_matching_transfer_credits_once(
    db: FakeDatabase, create: CreateHumoDeposit, match: MatchHumoPayment
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(50_000)))
    event = HumoPaymentReceived(amount=created.amount_to_pay, card_last4="1234", message_id=42)

    first = await match(event)
    replay = await match(event)

    assert first.outcome is MatchOutcome.CREDITED
    assert first.deposit_id == created.deposit_id
    assert replay.outcome is MatchOutcome.ALREADY_PROCESSED
    assert db.balance(user.id) == created.amount_to_pay.tiyin
    assert db.state.deposits[created.deposit_id].external_id == "tg:42"


async def test_transfer_with_unknown_amount_is_not_credited(
    db: FakeDatabase, create: CreateHumoDeposit, match: MatchHumoPayment
) -> None:
    user = db.add_user()
    assert user.id
    await create(CreateHumoDepositCommand(user.id, Money.from_uzs(50_000)))
    result = await match(
        HumoPaymentReceived(amount=Money.from_uzs(50_000), card_last4="1234", message_id=7)
    )
    assert result.outcome is MatchOutcome.UNMATCHED
    assert db.balance(user.id) == 0


async def test_late_transfer_within_grace_still_matches(
    db: FakeDatabase, create: CreateHumoDeposit, match: MatchHumoPayment, clock: FakeClock
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(20_000)))
    clock.current += TTL + timedelta(minutes=5)  # expired, but not yet swept
    result = await match(
        HumoPaymentReceived(amount=created.amount_to_pay, card_last4="1234", message_id=9)
    )
    assert result.outcome is MatchOutcome.CREDITED
