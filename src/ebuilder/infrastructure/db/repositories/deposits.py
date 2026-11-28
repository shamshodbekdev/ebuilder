from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError

from ebuilder.application.ports.repositories import DepositTotals, DuplicateDepositError
from ebuilder.domain.billing.entities import Deposit, DepositId, DepositStatus, PaymentProvider
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserId
from ebuilder.infrastructure.db.models import DepositModel

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy import Select
    from sqlalchemy.ext.asyncio import AsyncSession


_UNIQUE_CONSTRAINTS = ("uq_deposits_provider_external_id", "uq_deposits_humo_pending_amount")


class SqlDepositRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self, deposit_id: DepositId, *, for_update: bool = False) -> Deposit | None:
        stmt = select(DepositModel).where(DepositModel.id == deposit_id)
        return await self._one(stmt, for_update=for_update)

    async def get_by_external_id(
        self, provider: PaymentProvider, external_id: str, *, for_update: bool = False
    ) -> Deposit | None:
        stmt = select(DepositModel).where(
            DepositModel.provider == provider.value, DepositModel.external_id == external_id
        )
        return await self._one(stmt, for_update=for_update)

    async def find_pending_by_amount(
        self, provider: PaymentProvider, amount: Money, *, for_update: bool = False
    ) -> Deposit | None:
        stmt = select(DepositModel).where(
            DepositModel.provider == provider.value,
            DepositModel.status == DepositStatus.PENDING.value,
            DepositModel.amount == amount.tiyin,
        )
        return await self._one(stmt, for_update=for_update)

    async def list_pending(
        self, provider: PaymentProvider, *, created_before: datetime, limit: int
    ) -> Sequence[Deposit]:
        rows = await self._session.scalars(
            select(DepositModel)
            .where(
                DepositModel.provider == provider.value,
                DepositModel.status == DepositStatus.PENDING.value,
                DepositModel.created_at < created_before,
            )
            .order_by(DepositModel.created_at)
            .limit(limit)
        )
        return [_to_entity(r) for r in rows]

    async def expire_pending(self, provider: PaymentProvider, *, expired_before: datetime) -> int:
        result = await self._session.execute(
            update(DepositModel)
            .where(
                DepositModel.provider == provider.value,
                DepositModel.status == DepositStatus.PENDING.value,
                DepositModel.expires_at < expired_before,
            )
            .values(status=DepositStatus.EXPIRED.value)
            .returning(DepositModel.id)
        )
        return len(result.all())

    async def add(self, deposit: Deposit) -> None:
        row = DepositModel(id=deposit.id, created_at=deposit.created_at)
        _apply(deposit, row)
        try:
            # Savepoint: a uniqueness conflict must not abort the caller's whole transaction,
            # because HUMO allocation retries with a different amount.
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            if any(name in str(exc.orig) for name in _UNIQUE_CONSTRAINTS):
                raise DuplicateDepositError(str(exc.orig)) from exc
            raise

    async def save(self, deposit: Deposit) -> None:
        row = await self._session.get(DepositModel, deposit.id)
        if row is None:
            raise LookupError(f"deposit {deposit.id} does not exist")
        _apply(deposit, row)
        await self._session.flush()

    async def settled_totals(self, *, since: datetime, until: datetime) -> DepositTotals:
        count, total = (
            await self._session.execute(
                select(func.count(), func.coalesce(func.sum(DepositModel.amount), 0)).where(
                    DepositModel.status == DepositStatus.SUCCEEDED.value,
                    DepositModel.paid_at >= since,
                    DepositModel.paid_at < until,
                )
            )
        ).one()
        return DepositTotals(count=count, amount=Money(int(total)))

    async def _one(self, stmt: Select[tuple[DepositModel]], *, for_update: bool) -> Deposit | None:
        if for_update:
            # populate_existing: refresh an already-loaded row with the locked version.
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        row = await self._session.scalar(stmt)
        return _to_entity(row) if row else None


def _apply(deposit: Deposit, row: DepositModel) -> None:
    row.user_id = deposit.user_id
    row.provider = deposit.provider.value
    row.amount = deposit.amount.tiyin
    row.status = deposit.status.value
    row.external_id = deposit.external_id
    row.expires_at = deposit.expires_at
    row.paid_at = deposit.paid_at
    row.failure_reason = deposit.failure_reason


def _to_entity(row: DepositModel) -> Deposit:
    return Deposit(
        id=DepositId(row.id),
        user_id=UserId(row.user_id),
        provider=PaymentProvider(row.provider),
        amount=Money(row.amount),
        status=DepositStatus(row.status),
        created_at=row.created_at,
        expires_at=row.expires_at,
        external_id=row.external_id,
        paid_at=row.paid_at,
        failure_reason=row.failure_reason,
    )
