from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.payments.settlement import settle_deposit
from ebuilder.domain.billing.entities import PaymentProvider

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.billing.entities import DepositId
    from ebuilder.domain.shared.money import Money

log = structlog.get_logger(__name__)


class MatchOutcome(StrEnum):
    CREDITED = "credited"
    ALREADY_PROCESSED = "already_processed"
    UNMATCHED = "unmatched"


@dataclass(frozen=True, slots=True)
class HumoPaymentReceived:
    amount: Money
    card_last4: str
    # Telegram message id of the HUMO notification; it identifies the transfer, so a
    # replayed notification can never settle a second deposit.
    message_id: int


@dataclass(frozen=True, slots=True)
class MatchResult:
    outcome: MatchOutcome
    deposit_id: DepositId | None = None


class MatchHumoPayment:
    """Credit the pending HUMO deposit whose unique amount equals an incoming transfer."""

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, event: HumoPaymentReceived) -> MatchResult:
        external_id = f"tg:{event.message_id}"
        bound = log.bind(
            amount_tiyin=event.amount.tiyin, card_last4=event.card_last4, external_id=external_id
        )
        async with self._uow as uow:
            processed = await uow.deposits.get_by_external_id(PaymentProvider.HUMO, external_id)
            if processed is not None:
                bound.info("humo.notification_replayed", deposit_id=str(processed.id))
                return MatchResult(MatchOutcome.ALREADY_PROCESSED, processed.id)

            deposit = await uow.deposits.find_pending_by_amount(
                PaymentProvider.HUMO, event.amount, for_update=True
            )
            if deposit is None:
                # Money arrived but no open deposit expects it (wrong amount, or paid long after
                # expiry). Never guess: an operator must resolve it.
                bound.warning("humo.unmatched_payment")
                return MatchResult(MatchOutcome.UNMATCHED)

            await settle_deposit(
                uow,
                deposit,
                paid_amount=event.amount,
                external_id=external_id,
                now=self._clock.now(),
            )
            await uow.commit()
        return MatchResult(MatchOutcome.CREDITED, deposit.id)
