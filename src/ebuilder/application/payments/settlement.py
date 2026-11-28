"""Settling a deposit: the single code path through which external money enters the ledger."""

from __future__ import annotations

from typing import TYPE_CHECKING

import structlog

from ebuilder.domain.billing.entities import EntryKind, LedgerEntry
from ebuilder.domain.notifications.entities import Notification

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.application.ports.ledger import PostingResult
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.billing.entities import Deposit
    from ebuilder.domain.shared.money import Money

log = structlog.get_logger(__name__)


async def settle_deposit(
    uow: UnitOfWork,
    deposit: Deposit,
    *,
    paid_amount: Money,
    external_id: str | None,
    now: datetime,
) -> PostingResult:
    """Mark ``deposit`` succeeded and credit the user, inside the caller's unit of work.

    The caller must hold a row lock on the deposit (``for_update=True``) and commit afterwards.
    The ledger entry is keyed by the deposit id, so even a logic error upstream cannot credit
    the same deposit twice.

    The "balance credited" message is recorded in the same transaction (outbox), so the user
    is told exactly when the credit commits, and the worker sends it even if this process
    stops right after.
    """
    deposit.mark_succeeded(paid_amount=paid_amount, now=now, external_id=external_id)
    await uow.deposits.save(deposit)
    result = await uow.ledger.post(
        LedgerEntry.credit(
            user_id=deposit.user_id,
            amount=deposit.amount,
            kind=EntryKind.DEPOSIT,
            key=deposit.idempotency_key,
            deposit_id=deposit.id,
            description=f"{deposit.provider} deposit",
        )
    )
    if result.applied:
        await uow.notifications.add(Notification.deposit_credited(deposit, now))
    log.info(
        "deposit.settled",
        deposit_id=str(deposit.id),
        provider=deposit.provider.value,
        user_id=deposit.user_id,
        amount_tiyin=deposit.amount.tiyin,
        applied=result.applied,
    )
    return result
