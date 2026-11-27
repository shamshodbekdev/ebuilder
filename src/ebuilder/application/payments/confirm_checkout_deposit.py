from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.payments.settlement import settle_deposit
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.domain.billing.entities import AmountMismatchError, DepositStatus, PaymentProvider

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.payments import CheckoutGateway
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.billing.entities import DepositId

log = structlog.get_logger(__name__)


class ConfirmationOutcome(StrEnum):
    CREDITED = "credited"
    ALREADY_CREDITED = "already_credited"
    STILL_PENDING = "still_pending"
    CANCELED = "canceled"
    NOT_READY = "not_ready"  # invoice not attached yet; reconciliation will retry
    UNKNOWN_DEPOSIT = "unknown_deposit"
    REJECTED = "rejected"  # provider data inconsistent with our deposit; needs a human


class ConfirmCheckoutDeposit:
    """Bring a Checkout.uz deposit in line with the provider's authoritative status.

    Called by the webhook route and by the reconciliation job. Nothing from the webhook request
    is trusted: the status and amount are fetched from Checkout.uz with our API key. Running it
    any number of times, concurrently or not, credits the user at most once.
    """

    def __init__(self, uow: UnitOfWork, gateway: CheckoutGateway, clock: Clock) -> None:
        self._uow = uow
        self._gateway = gateway
        self._clock = clock

    async def __call__(self, deposit_id: DepositId) -> ConfirmationOutcome:
        async with self._uow as uow:
            deposit = await uow.deposits.get(deposit_id)
        if deposit is None or deposit.provider is not PaymentProvider.CHECKOUT:
            return ConfirmationOutcome.UNKNOWN_DEPOSIT
        if deposit.status is DepositStatus.SUCCEEDED:
            return ConfirmationOutcome.ALREADY_CREDITED
        if deposit.external_id is None:
            return ConfirmationOutcome.NOT_READY

        # Network call outside any transaction: no row lock is held while waiting on it.
        payment = await self._gateway.get_payment(deposit.external_id)
        bound = log.bind(deposit_id=str(deposit_id), external_id=deposit.external_id)
        if payment.external_id != deposit.external_id:
            bound.error("checkout.payment_id_mismatch", reported=payment.external_id)
            return ConfirmationOutcome.REJECTED

        async with self._uow as uow:
            locked = await uow.deposits.get(deposit_id, for_update=True)
            if locked is None:  # pragma: no cover - deleted between transactions
                return ConfirmationOutcome.UNKNOWN_DEPOSIT
            if locked.status is DepositStatus.SUCCEEDED:
                if payment.status is ProviderPaymentStatus.REVERSED:
                    # Money was returned to the payer after we credited it. The credit is not
                    # clawed back automatically (it might overdraw); flag it for an operator.
                    bound.critical("checkout.paid_deposit_reversed")
                return ConfirmationOutcome.ALREADY_CREDITED

            match payment.status:
                case ProviderPaymentStatus.PAID:
                    try:
                        await settle_deposit(
                            uow,
                            locked,
                            paid_amount=payment.amount,
                            external_id=payment.external_id,
                            now=self._clock.now(),
                        )
                    except AmountMismatchError:
                        bound.critical(
                            "checkout.amount_mismatch",
                            expected_tiyin=locked.amount.tiyin,
                            reported_tiyin=payment.amount.tiyin,
                        )
                        return ConfirmationOutcome.REJECTED
                    await uow.commit()
                    return ConfirmationOutcome.CREDITED
                case ProviderPaymentStatus.CANCELED | ProviderPaymentStatus.REVERSED:
                    if locked.status is DepositStatus.PENDING:
                        locked.mark_failed(f"provider_{payment.status.value}")
                        await uow.deposits.save(locked)
                        await uow.commit()
                    return ConfirmationOutcome.CANCELED
                case ProviderPaymentStatus.PENDING:
                    return ConfirmationOutcome.STILL_PENDING
