from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.payments.policy import HUMO_LIMITS, humo_unique_amount
from ebuilder.application.ports.repositories import DuplicateDepositError
from ebuilder.domain.billing.entities import Deposit, PaymentProvider
from ebuilder.domain.shared.errors import DomainError, NotFoundError

if TYPE_CHECKING:
    from datetime import datetime, timedelta

    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.billing.entities import DepositId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import UserId

log = structlog.get_logger(__name__)

_MAX_ALLOCATION_ATTEMPTS = 20


class HumoAmountsExhaustedError(DomainError):
    """Too many open HUMO deposits around this amount; the user should retry shortly."""

    code = "humo_amounts_exhausted"


@dataclass(frozen=True, slots=True)
class HumoTransferTarget:
    card_number: str
    card_holder: str


@dataclass(frozen=True, slots=True)
class CreateHumoDepositCommand:
    user_id: UserId
    amount: Money


@dataclass(frozen=True, slots=True)
class HumoDepositCreated:
    deposit_id: DepositId
    amount_to_pay: Money  # requested amount plus the unique tail; this is what gets credited
    card_number: str
    card_holder: str
    expires_at: datetime


class CreateHumoDeposit:
    """Reserve a unique transfer amount and tell the user where to send it.

    Uniqueness of the amount among pending HUMO deposits is guaranteed by a partial unique index.
    On a collision a new random tail is tried, and each attempt runs in its own savepoint.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        clock: Clock,
        target: HumoTransferTarget,
        ttl: timedelta,
        late_payment_grace: timedelta,
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._target = target
        self._ttl = ttl
        self._grace = late_payment_grace

    async def __call__(self, cmd: CreateHumoDepositCommand) -> HumoDepositCreated:
        HUMO_LIMITS.check(cmd.amount)
        now = self._clock.now()

        async with self._uow as uow:
            user = await uow.users.get(cmd.user_id)
            if user is None:
                raise NotFoundError("user not found")
            user.ensure_active()
            # Free amounts held by long-dead deposits before allocating a new one.
            await uow.deposits.expire_pending(
                PaymentProvider.HUMO, expired_before=now - self._grace
            )
            deposit = await self._allocate(uow, cmd, now)
            await uow.commit()

        log.info(
            "humo.deposit_created",
            deposit_id=str(deposit.id),
            user_id=cmd.user_id,
            amount_tiyin=deposit.amount.tiyin,
        )
        return HumoDepositCreated(
            deposit_id=deposit.id,
            amount_to_pay=deposit.amount,
            card_number=self._target.card_number,
            card_holder=self._target.card_holder,
            expires_at=deposit.expires_at,
        )

    async def _allocate(
        self, uow: UnitOfWork, cmd: CreateHumoDepositCommand, now: datetime
    ) -> Deposit:
        for _ in range(_MAX_ALLOCATION_ATTEMPTS):
            deposit = Deposit.create(
                user_id=cmd.user_id,
                provider=PaymentProvider.HUMO,
                amount=humo_unique_amount(cmd.amount),
                now=now,
                ttl=self._ttl,
            )
            try:
                await uow.deposits.add(deposit)
            except DuplicateDepositError:
                continue
            return deposit
        log.warning("humo.amount_allocation_exhausted", amount_tiyin=cmd.amount.tiyin)
        raise HumoAmountsExhaustedError
