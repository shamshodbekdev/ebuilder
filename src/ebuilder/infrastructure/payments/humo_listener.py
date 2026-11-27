"""Bridge from ``humo_auto_pay`` transactions to the ``MatchHumoPayment`` use case."""

from __future__ import annotations

import asyncio
from decimal import Decimal
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.payments.match_humo_payment import HumoPaymentReceived
from ebuilder.domain.shared.money import TIYIN_PER_UZS, Money

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from humo_auto_pay import Transaction

    from ebuilder.application.payments.match_humo_payment import MatchResult

log = structlog.get_logger(__name__)

# Retry schedule for transient failures (e.g. PostgreSQL restarting). The notification exists
# only in this process's memory, so giving up loses the automatic credit; keep trying for ~2 min.
RETRY_DELAYS_SECONDS = (1, 2, 5, 10, 20, 30, 60)


def to_payment_event(tx: Transaction) -> HumoPaymentReceived | None:
    """Convert a library transaction; returns None for anything we must not auto-credit."""
    if tx.currency.upper() != "UZS":
        log.warning("humo.non_uzs_payment", currency=tx.currency, message_id=tx.message_id)
        return None
    if tx.message_id is None:
        log.warning("humo.payment_without_message_id")
        return None
    tiyin = Decimal(tx.amount) * TIYIN_PER_UZS
    if tiyin <= 0 or tiyin != tiyin.to_integral_value():
        log.warning("humo.invalid_amount", amount=str(tx.amount), message_id=tx.message_id)
        return None
    return HumoPaymentReceived(
        amount=Money(int(tiyin)), card_last4=tx.card.last4, message_id=tx.message_id
    )


class HumoPaymentHandler:
    """Callback given to ``HumoAutoPay.start``.

    ``match`` runs one ``MatchHumoPayment`` call in a fresh DI request scope. It is idempotent
    (keyed by Telegram message id), so retrying after an ambiguous failure is safe.
    """

    def __init__(
        self,
        match: Callable[[HumoPaymentReceived], Awaitable[MatchResult]],
        *,
        retry_delays: tuple[float, ...] = RETRY_DELAYS_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._match = match
        self._delays = retry_delays
        self._sleep = sleep

    async def __call__(self, tx: Transaction) -> None:
        event = to_payment_event(tx)
        if event is None:
            return
        bound = log.bind(message_id=event.message_id, amount_tiyin=event.amount.tiyin)
        for attempt, delay in enumerate((*self._delays, None), start=1):
            try:
                result = await self._match(event)
            except Exception as exc:
                if delay is None:
                    # Everything needed for manual crediting is in this log line.
                    bound.critical(
                        "humo.payment_not_recorded",
                        attempts=attempt,
                        card_last4=event.card_last4,
                        error=type(exc).__name__,
                    )
                    return
                bound.warning("humo.match_retry", attempt=attempt, error=type(exc).__name__)
                await self._sleep(delay)
                continue
            bound.info("humo.payment_processed", outcome=result.outcome.value)
            return
