"""PostgreSQL implementation of the money ledger.

Correctness argument, in short:

* **No overdraft.** The balance change is a single conditional statement,
  ``UPDATE balances SET amount = amount + :delta WHERE user_id = :u AND amount + :delta >= 0``.
  Under READ COMMITTED, PostgreSQL re-checks the WHERE clause against the newest row version
  after taking the row lock, so two concurrent debits can never both pass a stale check. The
  ``CHECK (amount >= 0)`` constraint is a final backstop.
* **Exactly once.** ``transactions.idempotency_key`` is UNIQUE. The balance update and the
  entry insert run in one SAVEPOINT. If a concurrent request wins the race to insert the same
  key, the savepoint is rolled back, so the balance change is undone too, and the winner's
  entry is returned with ``applied=False``.
* **Atomic with the caller.** Everything runs in the unit of work's transaction, so a deposit
  status change and its ledger credit are committed together or not at all.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import insert, select, update
from sqlalchemy.exc import IntegrityError

from ebuilder.application.ports.ledger import PostingResult
from ebuilder.domain.billing.entities import (
    Balance,
    DepositId,
    EntryKind,
    InsufficientFundsError,
    LedgerEntry,
    LedgerEntryId,
)
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserId
from ebuilder.infrastructure.db.models import BalanceModel, TransactionModel

if TYPE_CHECKING:
    from collections.abc import Sequence

    from sqlalchemy.ext.asyncio import AsyncSession

_IDEMPOTENCY_CONSTRAINT = "uq_transactions_idempotency_key"


class SqlLedger:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def post(self, entry: LedgerEntry) -> PostingResult:
        existing = await self._find_by_key(entry.idempotency_key)
        if existing is not None:
            return PostingResult(entry=_ensure_same(existing, entry), applied=False)

        try:
            async with self._session.begin_nested():
                balance_after = await self._apply_delta(entry.user_id, entry.amount)
                row = await self._session.scalar(
                    insert(TransactionModel)
                    .values(
                        user_id=entry.user_id,
                        amount=entry.amount,
                        balance_after=balance_after,
                        kind=entry.kind.value,
                        idempotency_key=entry.idempotency_key,
                        description=entry.description[:255],
                        deposit_id=entry.deposit_id,
                        bot_id=entry.bot_id,
                    )
                    .returning(TransactionModel)
                )
        except IntegrityError as exc:
            if _IDEMPOTENCY_CONSTRAINT not in str(exc.orig):
                raise
            # Lost a race against a concurrent post with the same key; the savepoint rollback
            # has already undone our balance change.
            winner = await self._find_by_key(entry.idempotency_key)
            if winner is None:  # pragma: no cover - would mean the winner rolled back
                raise
            return PostingResult(entry=_ensure_same(winner, entry), applied=False)

        assert row is not None  # INSERT ... RETURNING always yields the row
        return PostingResult(entry=_to_entity(row), applied=True)

    async def balance(self, user_id: UserId) -> Balance:
        amount = await self._session.scalar(
            select(BalanceModel.amount).where(BalanceModel.user_id == user_id)
        )
        if amount is None:
            raise LookupError(f"user {user_id} has no balance row")
        return Balance(user_id=user_id, amount=Money(amount))

    async def history(
        self, user_id: UserId, *, limit: int = 20, before_id: int | None = None
    ) -> Sequence[LedgerEntry]:
        stmt = select(TransactionModel).where(TransactionModel.user_id == user_id)
        if before_id is not None:
            stmt = stmt.where(TransactionModel.id < before_id)
        rows = await self._session.scalars(
            stmt.order_by(TransactionModel.id.desc()).limit(min(max(limit, 1), 100))
        )
        return [_to_entity(r) for r in rows]

    # ------------------------------------------------------------------ internals

    async def _apply_delta(self, user_id: UserId, delta: int) -> int:
        new_amount = await self._session.scalar(
            update(BalanceModel)
            .where(BalanceModel.user_id == user_id, BalanceModel.amount + delta >= 0)
            .values(amount=BalanceModel.amount + delta)
            .returning(BalanceModel.amount)
        )
        if new_amount is not None:
            return new_amount
        # Distinguish "no such user" (a programming error) from "not enough money".
        exists = await self._session.scalar(
            select(BalanceModel.user_id).where(BalanceModel.user_id == user_id)
        )
        if exists is None:
            raise LookupError(f"user {user_id} has no balance row")
        raise InsufficientFundsError

    async def _find_by_key(self, key: str) -> TransactionModel | None:
        row: TransactionModel | None = await self._session.scalar(
            select(TransactionModel).where(TransactionModel.idempotency_key == key)
        )
        return row


def _ensure_same(row: TransactionModel, entry: LedgerEntry) -> LedgerEntry:
    """A reused idempotency key must describe the same movement; otherwise it is a bug."""
    if (row.user_id, row.amount, row.kind) != (entry.user_id, entry.amount, entry.kind.value):
        raise ValueError(f"idempotency key {entry.idempotency_key!r} reused for another entry")
    return _to_entity(row)


def _to_entity(row: TransactionModel) -> LedgerEntry:
    return LedgerEntry(
        id=LedgerEntryId(row.id),
        user_id=UserId(row.user_id),
        amount=row.amount,
        kind=EntryKind(row.kind),
        idempotency_key=row.idempotency_key,
        description=row.description,
        deposit_id=DepositId(row.deposit_id) if row.deposit_id else None,
        bot_id=BotId(row.bot_id) if row.bot_id else None,
        balance_after=Money(row.balance_after),
        created_at=row.created_at,
    )
