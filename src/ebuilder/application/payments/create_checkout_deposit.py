from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.payments.policy import CHECKOUT_LIMITS
from ebuilder.application.ports.payments import PaymentGatewayError
from ebuilder.domain.billing.entities import Deposit, PaymentProvider
from ebuilder.domain.shared.errors import NotFoundError

if TYPE_CHECKING:
    from datetime import datetime, timedelta

    from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.payments import CheckoutGateway
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.billing.entities import DepositId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import UserId

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class CreateCheckoutDepositCommand:
    user_id: UserId
    amount: Money


@dataclass(frozen=True, slots=True)
class CheckoutDepositCreated:
    deposit_id: DepositId
    amount: Money
    pay_url: str
    expires_at: datetime


class CreateCheckoutDeposit:
    """Open a deposit and a Checkout.uz invoice for it.

    The deposit is committed *before* calling the provider, so a webhook that arrives
    immediately always finds it. The provider call happens outside any DB transaction, so no
    row locks are held during network I/O.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        gateway: CheckoutGateway,
        webhook_urls: CheckoutWebhookUrls,
        clock: Clock,
        invoice_ttl: timedelta,
    ) -> None:
        self._uow = uow
        self._gateway = gateway
        self._urls = webhook_urls
        self._clock = clock
        self._ttl = invoice_ttl

    async def __call__(self, cmd: CreateCheckoutDepositCommand) -> CheckoutDepositCreated:
        CHECKOUT_LIMITS.check(cmd.amount)

        async with self._uow as uow:
            user = await uow.users.get(cmd.user_id)
            if user is None:
                raise NotFoundError("user not found")
            user.ensure_active()
            deposit = Deposit.create(
                user_id=cmd.user_id,
                provider=PaymentProvider.CHECKOUT,
                amount=cmd.amount,
                now=self._clock.now(),
                ttl=self._ttl,
            )
            await uow.deposits.add(deposit)
            await uow.commit()

        try:
            invoice = await self._gateway.create_invoice(
                deposit_id=deposit.id,
                amount=deposit.amount,
                description=f"eBuilder balance top-up #{str(deposit.id)[:8]}",
                webhook_url=self._urls.for_deposit(deposit.id),
                expire_seconds=int(self._ttl.total_seconds()),
            )
        except PaymentGatewayError:
            await self._mark_failed(deposit.id, "invoice_creation_failed")
            raise

        async with self._uow as uow:
            locked = await uow.deposits.get(deposit.id, for_update=True)
            if locked is None:  # pragma: no cover - deleted between transactions
                raise NotFoundError("deposit disappeared")
            locked.attach_external_id(invoice.external_id)
            await uow.deposits.save(locked)
            await uow.commit()

        log.info(
            "checkout.deposit_created",
            deposit_id=str(deposit.id),
            user_id=cmd.user_id,
            amount_tiyin=deposit.amount.tiyin,
            external_id=invoice.external_id,
        )
        return CheckoutDepositCreated(
            deposit_id=deposit.id,
            amount=deposit.amount,
            pay_url=invoice.pay_url,
            expires_at=deposit.expires_at,
        )

    async def _mark_failed(self, deposit_id: DepositId, reason: str) -> None:
        async with self._uow as uow:
            locked = await uow.deposits.get(deposit_id, for_update=True)
            if locked is not None:
                locked.mark_failed(reason)
                await uow.deposits.save(locked)
                await uow.commit()
        log.warning("checkout.invoice_failed", deposit_id=str(deposit_id), reason=reason)
