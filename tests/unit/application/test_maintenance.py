from __future__ import annotations

from datetime import timedelta

from ebuilder.application.payments.confirm_checkout_deposit import ConfirmCheckoutDeposit
from ebuilder.application.payments.create_checkout_deposit import (
    CreateCheckoutDeposit,
    CreateCheckoutDepositCommand,
)
from ebuilder.application.payments.maintenance import (
    ExpireStaleDeposits,
    ReconcileCheckoutDeposits,
)
from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.domain.billing.entities import DepositStatus
from ebuilder.domain.shared.money import Money
from tests.fakes import FakeCheckoutGateway, FakeClock, FakeDatabase, FakeUnitOfWork


async def test_reconciliation_credits_paid_invoices_without_webhook() -> None:
    db, gateway, clock = FakeDatabase(), FakeCheckoutGateway(), FakeClock()
    urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
    create = CreateCheckoutDeposit(FakeUnitOfWork(db), gateway, urls, clock, timedelta(hours=1))
    confirm = ConfirmCheckoutDeposit(FakeUnitOfWork(db), gateway, clock)
    reconcile = ReconcileCheckoutDeposits(
        FakeUnitOfWork(db), confirm, clock, min_age=timedelta(minutes=2)
    )
    user = db.add_user()
    assert user.id
    paid = await create(CreateCheckoutDepositCommand(user.id, Money.from_uzs(10_000)))
    unpaid = await create(CreateCheckoutDepositCommand(user.id, Money.from_uzs(20_000)))
    gateway.set_status(f"uuid-{paid.deposit_id}", ProviderPaymentStatus.PAID)

    too_early = await reconcile()
    assert too_early.checked == 0  # webhook still has its head start

    clock.current += timedelta(minutes=3)
    report = await reconcile()
    assert (report.checked, report.credited) == (2, 1)
    assert db.balance(user.id) == Money.from_uzs(10_000).tiyin
    assert db.state.deposits[unpaid.deposit_id].status is DepositStatus.PENDING

    gateway.fail_status = True
    assert (await reconcile()).failed_lookups == 1


async def test_expire_stale_deposits_respects_grace() -> None:
    db, gateway, clock = FakeDatabase(), FakeCheckoutGateway(), FakeClock()
    urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
    create = CreateCheckoutDeposit(FakeUnitOfWork(db), gateway, urls, clock, timedelta(hours=1))
    expire = ExpireStaleDeposits(FakeUnitOfWork(db), clock, grace=timedelta(minutes=30))
    user = db.add_user()
    assert user.id
    created = await create(CreateCheckoutDepositCommand(user.id, Money.from_uzs(10_000)))

    clock.current += timedelta(hours=1, minutes=29)
    assert (await expire())["checkout"] == 0
    clock.current += timedelta(minutes=2)
    assert (await expire())["checkout"] == 1
    assert db.state.deposits[created.deposit_id].status is DepositStatus.EXPIRED
