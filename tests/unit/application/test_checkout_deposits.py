from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.payments.confirm_checkout_deposit import (
    ConfirmationOutcome,
    ConfirmCheckoutDeposit,
)
from ebuilder.application.payments.create_checkout_deposit import (
    CreateCheckoutDeposit,
    CreateCheckoutDepositCommand,
)
from ebuilder.application.payments.policy import DepositAmountOutOfRangeError
from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.application.ports.payments import PaymentGatewayError, ProviderPaymentStatus
from ebuilder.domain.billing.entities import DepositId, DepositStatus
from ebuilder.domain.shared.errors import NotFoundError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserBannedError, UserId
from tests.fakes import FakeCheckoutGateway, FakeClock, FakeDatabase, FakeUnitOfWork

AMOUNT = Money.from_uzs(50_000)


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def gateway() -> FakeCheckoutGateway:
    return FakeCheckoutGateway()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def create(
    db: FakeDatabase, gateway: FakeCheckoutGateway, clock: FakeClock
) -> CreateCheckoutDeposit:
    urls = CheckoutWebhookUrls("https://ebuilder.uz/", WebhookTokenSigner(b"s" * 32))
    return CreateCheckoutDeposit(FakeUnitOfWork(db), gateway, urls, clock, timedelta(hours=1))


@pytest.fixture
def confirm(
    db: FakeDatabase, gateway: FakeCheckoutGateway, clock: FakeClock
) -> ConfirmCheckoutDeposit:
    return ConfirmCheckoutDeposit(FakeUnitOfWork(db), gateway, clock)


async def test_create_opens_invoice_with_signed_webhook(
    db: FakeDatabase, gateway: FakeCheckoutGateway, create: CreateCheckoutDeposit
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))

    deposit = db.state.deposits[created.deposit_id]
    assert deposit.status is DepositStatus.PENDING
    assert deposit.external_id == f"uuid-{created.deposit_id}"
    assert created.pay_url.startswith("https://checkout.uz/pay/")
    assert gateway.last_webhook_url.startswith(
        f"https://ebuilder.uz/payments/checkout/webhook/{created.deposit_id}/"
    )


@pytest.mark.parametrize("uzs", [999, 10_000_001])
async def test_create_enforces_provider_limits(
    db: FakeDatabase, create: CreateCheckoutDeposit, uzs: int
) -> None:
    user = db.add_user()
    assert user.id
    with pytest.raises(DepositAmountOutOfRangeError):
        await create(CreateCheckoutDepositCommand(user.id, Money.from_uzs(uzs)))


async def test_create_rejects_fractional_uzs(
    db: FakeDatabase, create: CreateCheckoutDeposit
) -> None:
    user = db.add_user()
    assert user.id
    with pytest.raises(DepositAmountOutOfRangeError):
        await create(CreateCheckoutDepositCommand(user.id, Money(5_000_050)))


async def test_create_requires_active_user(db: FakeDatabase, create: CreateCheckoutDeposit) -> None:
    banned = db.add_user(banned=True)
    assert banned.id
    with pytest.raises(UserBannedError):
        await create(CreateCheckoutDepositCommand(banned.id, AMOUNT))
    with pytest.raises(NotFoundError):
        await create(CreateCheckoutDepositCommand(UserId(999), AMOUNT))


async def test_gateway_failure_marks_deposit_failed(
    db: FakeDatabase, gateway: FakeCheckoutGateway, create: CreateCheckoutDeposit
) -> None:
    user = db.add_user()
    assert user.id
    gateway.fail_create = True
    with pytest.raises(PaymentGatewayError):
        await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    [deposit] = db.state.deposits.values()
    assert deposit.status is DepositStatus.FAILED


async def test_paid_invoice_is_credited_exactly_once(
    db: FakeDatabase,
    gateway: FakeCheckoutGateway,
    create: CreateCheckoutDeposit,
    confirm: ConfirmCheckoutDeposit,
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    gateway.set_status(f"uuid-{created.deposit_id}", ProviderPaymentStatus.PAID)

    assert await confirm(created.deposit_id) is ConfirmationOutcome.CREDITED
    assert await confirm(created.deposit_id) is ConfirmationOutcome.ALREADY_CREDITED
    assert db.balance(user.id) == AMOUNT.tiyin
    assert len(db.state.entries) == 1
    assert db.state.deposits[created.deposit_id].status is DepositStatus.SUCCEEDED


async def test_pending_invoice_changes_nothing(
    db: FakeDatabase, create: CreateCheckoutDeposit, confirm: ConfirmCheckoutDeposit
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    assert await confirm(created.deposit_id) is ConfirmationOutcome.STILL_PENDING
    assert db.balance(user.id) == 0


async def test_amount_mismatch_is_rejected_without_credit(
    db: FakeDatabase,
    gateway: FakeCheckoutGateway,
    create: CreateCheckoutDeposit,
    confirm: ConfirmCheckoutDeposit,
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    gateway.set_status(
        f"uuid-{created.deposit_id}", ProviderPaymentStatus.PAID, Money.from_uzs(1_000)
    )
    assert await confirm(created.deposit_id) is ConfirmationOutcome.REJECTED
    assert db.balance(user.id) == 0
    assert db.state.deposits[created.deposit_id].status is DepositStatus.PENDING


@pytest.mark.parametrize("status", [ProviderPaymentStatus.CANCELED, ProviderPaymentStatus.REVERSED])
async def test_canceled_invoice_fails_deposit(
    db: FakeDatabase,
    gateway: FakeCheckoutGateway,
    create: CreateCheckoutDeposit,
    confirm: ConfirmCheckoutDeposit,
    status: ProviderPaymentStatus,
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    gateway.set_status(f"uuid-{created.deposit_id}", status)
    assert await confirm(created.deposit_id) is ConfirmationOutcome.CANCELED
    assert db.state.deposits[created.deposit_id].status is DepositStatus.FAILED


async def test_reversal_after_credit_keeps_credit_and_reports_already_credited(
    db: FakeDatabase,
    gateway: FakeCheckoutGateway,
    create: CreateCheckoutDeposit,
    confirm: ConfirmCheckoutDeposit,
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    external = f"uuid-{created.deposit_id}"
    gateway.set_status(external, ProviderPaymentStatus.PAID)
    await confirm(created.deposit_id)
    gateway.set_status(external, ProviderPaymentStatus.REVERSED)
    # Already-succeeded deposits short-circuit before calling the provider again.
    assert await confirm(created.deposit_id) is ConfirmationOutcome.ALREADY_CREDITED
    assert db.balance(user.id) == AMOUNT.tiyin


async def test_unknown_and_not_ready_deposits(
    db: FakeDatabase,
    gateway: FakeCheckoutGateway,
    create: CreateCheckoutDeposit,
    confirm: ConfirmCheckoutDeposit,
) -> None:
    assert await confirm(DepositId(uuid4())) is ConfirmationOutcome.UNKNOWN_DEPOSIT

    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    db.state.deposits[created.deposit_id].external_id = None
    assert await confirm(created.deposit_id) is ConfirmationOutcome.NOT_READY
    assert gateway.status_calls == 0


async def test_gateway_outage_during_confirmation_propagates(
    db: FakeDatabase,
    gateway: FakeCheckoutGateway,
    create: CreateCheckoutDeposit,
    confirm: ConfirmCheckoutDeposit,
) -> None:
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, AMOUNT))
    gateway.fail_status = True
    with pytest.raises(PaymentGatewayError):
        await confirm(created.deposit_id)
    assert db.balance(user.id) == 0
