"""Settling a deposit records exactly one "balance credited" notification."""

from __future__ import annotations

from datetime import timedelta

import pytest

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
from ebuilder.domain.notifications.entities import NotificationKind, NotificationStatus
from ebuilder.domain.shared.money import Money
from tests.fakes import FakeCheckoutGateway, FakeClock, FakeDatabase, FakeUnitOfWork

AMOUNT = Money.from_uzs(50_000)


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


async def test_checkout_credit_records_one_notification(db: FakeDatabase, clock: FakeClock) -> None:
    gateway = FakeCheckoutGateway()
    urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
    create = CreateCheckoutDeposit(FakeUnitOfWork(db), gateway, urls, clock, timedelta(hours=1))
    confirm = ConfirmCheckoutDeposit(FakeUnitOfWork(db), gateway, clock)
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    assert await confirm(created.deposit_id) is ConfirmationOutcome.STILL_PENDING
    assert db.state.notifications == {}

    gateway.set_status(f"uuid-{created.deposit_id}", ProviderPaymentStatus.PAID)
    outcomes = [await confirm(created.deposit_id) for _ in range(3)]  # webhook + retries

    assert outcomes[0] is ConfirmationOutcome.CREDITED
    [n] = db.state.notifications.values()
    assert (n.user_id, n.kind, n.status) == (
        user.id,
        NotificationKind.DEPOSIT_CREDITED,
        NotificationStatus.PENDING,
    )
    assert n.dedupe_key == f"deposit:{created.deposit_id}"
    assert n.payload == {"amount": AMOUNT.tiyin, "provider": "checkout"}
    assert n.next_attempt_at == clock.now()


async def test_rejected_checkout_payment_records_nothing(
    db: FakeDatabase, clock: FakeClock
) -> None:
    gateway = FakeCheckoutGateway()
    urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
    create = CreateCheckoutDeposit(FakeUnitOfWork(db), gateway, urls, clock, timedelta(hours=1))
    confirm = ConfirmCheckoutDeposit(FakeUnitOfWork(db), gateway, clock)
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    external = f"uuid-{created.deposit_id}"
    gateway.set_status(external, ProviderPaymentStatus.PAID, Money.from_uzs(1_000))
    assert await confirm(created.deposit_id) is ConfirmationOutcome.REJECTED
    gateway.set_status(external, ProviderPaymentStatus.CANCELED, AMOUNT)
    assert await confirm(created.deposit_id) is ConfirmationOutcome.CANCELED
    assert db.state.notifications == {}


async def test_humo_credit_records_one_notification(db: FakeDatabase, clock: FakeClock) -> None:
    target = HumoTransferTarget(card_number="9860123412341234", card_holder="SHAMSHODBEK")
    create = CreateHumoDeposit(
        FakeUnitOfWork(db),
        clock,
        target,
        ttl=timedelta(minutes=15),
        late_payment_grace=timedelta(minutes=30),
    )
    match = MatchHumoPayment(FakeUnitOfWork(db), clock)
    user = db.add_user()
    assert user.id
    created = await create(CreateHumoDepositCommand(user.id, AMOUNT))
    event = HumoPaymentReceived(amount=created.amount_to_pay, card_last4="1234", message_id=42)

    assert (await match(event)).outcome is MatchOutcome.CREDITED
    assert (await match(event)).outcome is MatchOutcome.ALREADY_PROCESSED

    [n] = db.state.notifications.values()
    assert n.user_id == user.id
    assert n.payload == {"amount": created.amount_to_pay.tiyin, "provider": "humo"}
