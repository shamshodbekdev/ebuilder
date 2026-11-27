"""Periodic jobs that keep deposits consistent even when webhooks are lost."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.payments.confirm_checkout_deposit import ConfirmationOutcome
from ebuilder.application.ports.payments import PaymentGatewayError
from ebuilder.domain.billing.entities import PaymentProvider

if TYPE_CHECKING:
    from datetime import timedelta

    from ebuilder.application.payments.confirm_checkout_deposit import ConfirmCheckoutDeposit
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class ReconciliationReport:
    checked: int
    credited: int
    failed_lookups: int


class ReconcileCheckoutDeposits:
    """Poll Checkout.uz for pending deposits, in case a webhook never arrived.

    Webhook delivery and retries are undocumented for Checkout.uz v2, so this job is the
    safety net that makes crediting independent of webhook delivery.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        confirm: ConfirmCheckoutDeposit,
        clock: Clock,
        *,
        min_age: timedelta,
        batch_size: int = 50,
    ) -> None:
        self._uow = uow
        self._confirm = confirm
        self._clock = clock
        self._min_age = min_age
        self._batch = batch_size

    async def __call__(self) -> ReconciliationReport:
        async with self._uow as uow:
            pending = await uow.deposits.list_pending(
                PaymentProvider.CHECKOUT,
                created_before=self._clock.now() - self._min_age,
                limit=self._batch,
            )
        credited = failed = 0
        for deposit in pending:
            try:
                outcome = await self._confirm(deposit.id)
            except PaymentGatewayError:
                failed += 1
                continue
            credited += outcome is ConfirmationOutcome.CREDITED
        report = ReconciliationReport(
            checked=len(pending), credited=credited, failed_lookups=failed
        )
        if pending:
            log.info("checkout.reconciled", **asdict(report))
        return report


class ExpireStaleDeposits:
    """Expire pending deposits past their deadline (plus a grace period for late payments)."""

    def __init__(self, uow: UnitOfWork, clock: Clock, *, grace: timedelta) -> None:
        self._uow = uow
        self._clock = clock
        self._grace = grace

    async def __call__(self) -> dict[str, int]:
        cutoff = self._clock.now() - self._grace
        expired: dict[str, int] = {}
        async with self._uow as uow:
            for provider in PaymentProvider:
                expired[provider.value] = await uow.deposits.expire_pending(
                    provider, expired_before=cutoff
                )
            await uow.commit()
        if any(expired.values()):
            log.info("deposits.expired", **expired)
        return expired
