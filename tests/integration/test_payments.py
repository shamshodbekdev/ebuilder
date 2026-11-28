"""Payment use cases against real PostgreSQL: concurrency and uniqueness guarantees."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import TYPE_CHECKING

import pytest

from ebuilder.application.payments import policy
from ebuilder.application.payments.confirm_checkout_deposit import (
    ConfirmationOutcome,
    ConfirmCheckoutDeposit,
)
from ebuilder.application.payments.create_checkout_deposit import (
    CreateCheckoutDeposit,
    CreateCheckoutDepositCommand,
)
from ebuilder.application.payments.create_humo_deposit import (
    CreateHumoDeposit,
    CreateHumoDepositCommand,
    HumoTransferTarget,
)
from ebuilder.application.payments.match_humo_payment import (
    HumoPaymentReceived,
    MatchHumoPayment,
    MatchOutcome,
)
from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.domain.shared.money import Money
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from tests.fakes import FakeCheckoutGateway

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User, UserId

pytestmark = pytest.mark.integration

TARGET = HumoTransferTarget(card_number="9860123412341234", card_holder="TEST")


async def balance(factory: async_sessionmaker[AsyncSession], user_id: UserId) -> int:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        return (await uow.ledger.balance(user_id)).amount.tiyin


async def test_concurrent_webhooks_credit_checkout_deposit_once(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    gateway, clock = FakeCheckoutGateway(), SystemClock()
    urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
    create = CreateCheckoutDeposit(
        SqlAlchemyUnitOfWork(session_factory), gateway, urls, clock, timedelta(hours=1)
    )
    created = await create(CreateCheckoutDepositCommand(user.id, Money.from_uzs(75_000)))
    gateway.set_status(f"uuid-{created.deposit_id}", ProviderPaymentStatus.PAID)

    # Each concurrent delivery runs in its own request scope, i.e. its own unit of work.
    outcomes = await asyncio.gather(
        *(
            ConfirmCheckoutDeposit(SqlAlchemyUnitOfWork(session_factory), gateway, clock)(
                created.deposit_id
            )
            for _ in range(10)
        )
    )
    assert outcomes.count(ConfirmationOutcome.CREDITED) == 1
    assert set(outcomes) <= {ConfirmationOutcome.CREDITED, ConfirmationOutcome.ALREADY_CREDITED}
    assert await balance(session_factory, user.id) == Money.from_uzs(75_000).tiyin


async def test_concurrent_humo_allocations_get_distinct_amounts(
    session_factory: async_sessionmaker[AsyncSession],
    make_user: Callable[..., Awaitable[User]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Squeeze 20 parallel deposits into a 60-value tail space: the DB must keep them unique.

    The space is small enough to force many collisions (and savepoint retries), yet large enough
    that a request exhausting all 20 attempts is vanishingly unlikely (< 1e-6). With 25 values
    the last requests saw so few free amounts that the test failed by chance in ~1 of 10 runs.
    """
    user = await make_user()
    assert user.id
    uid = user.id
    real_randbelow = policy.secrets.randbelow
    monkeypatch.setattr(policy.secrets, "randbelow", lambda _: real_randbelow(60))

    def make() -> CreateHumoDeposit:
        return CreateHumoDeposit(
            SqlAlchemyUnitOfWork(session_factory),
            SystemClock(),
            TARGET,
            ttl=timedelta(minutes=15),
            late_payment_grace=timedelta(minutes=30),
        )

    created = await asyncio.gather(
        *(make()(CreateHumoDepositCommand(uid, Money.from_uzs(30_000))) for _ in range(20))
    )
    amounts = [c.amount_to_pay for c in created]
    assert len(set(amounts)) == 20


async def test_humo_transfer_is_matched_and_replay_is_ignored(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    clock = SystemClock()
    create = CreateHumoDeposit(
        SqlAlchemyUnitOfWork(session_factory),
        clock,
        TARGET,
        ttl=timedelta(minutes=15),
        late_payment_grace=timedelta(minutes=30),
    )
    match = MatchHumoPayment(SqlAlchemyUnitOfWork(session_factory), clock)
    created = await create(CreateHumoDepositCommand(user.id, Money.from_uzs(40_000)))
    event = HumoPaymentReceived(amount=created.amount_to_pay, card_last4="1234", message_id=555)

    results = await asyncio.gather(
        match(event), MatchHumoPayment(SqlAlchemyUnitOfWork(session_factory), clock)(event)
    )
    outcomes = sorted(r.outcome for r in results)
    assert outcomes.count(MatchOutcome.CREDITED) == 1
    assert await balance(session_factory, user.id) == created.amount_to_pay.tiyin

    assert (await match(event)).outcome is MatchOutcome.ALREADY_PROCESSED
