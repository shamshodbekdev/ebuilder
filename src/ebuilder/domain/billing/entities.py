"""Billing model: balances, ledger entries and deposits.

The ledger is the source of truth. Each change to a user's money is one immutable
``LedgerEntry`` with a signed amount, and ``Balance`` is a projection that persistence keeps
in step with the ledger inside the same database transaction. Competitor builders kept only a
mutable ``pul`` column, which left no audit trail and lost money to race conditions
(ANALYSIS.md §3.1).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, NewType, Self
from uuid import UUID, uuid4

from ebuilder.domain.shared.errors import (
    DomainError,
    InvalidStateTransitionError,
    ValidationError,
)

if TYPE_CHECKING:
    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.users.entities import UserId

DepositId = NewType("DepositId", UUID)
LedgerEntryId = NewType("LedgerEntryId", int)

_IDEMPOTENCY_KEY = re.compile(r"^[a-z_]+:[A-Za-z0-9._:-]{1,100}$")


class InsufficientFundsError(DomainError):
    code = "insufficient_funds"


class AmountMismatchError(DomainError):
    """A provider reported a paid amount that differs from the deposit we created."""

    code = "amount_mismatch"


class DepositExpiredError(DomainError):
    code = "deposit_expired"


# ---------------------------------------------------------------------------- balance


@dataclass(frozen=True, slots=True)
class Balance:
    user_id: UserId
    amount: Money

    def can_afford(self, price: Money) -> bool:
        return self.amount >= price


# ---------------------------------------------------------------------------- ledger


class EntryKind(StrEnum):
    DEPOSIT = "deposit"
    REFUND = "refund"
    REFERRAL_BONUS = "referral_bonus"
    BOT_PURCHASE = "bot_purchase"
    BOT_RENEWAL = "bot_renewal"
    ADJUSTMENT = "adjustment"  # manual admin correction; either sign

    @property
    def is_credit(self) -> bool:
        return self in _CREDIT_KINDS

    @property
    def is_debit(self) -> bool:
        return self in _DEBIT_KINDS


_CREDIT_KINDS = frozenset({EntryKind.DEPOSIT, EntryKind.REFUND, EntryKind.REFERRAL_BONUS})
_DEBIT_KINDS = frozenset({EntryKind.BOT_PURCHASE, EntryKind.BOT_RENEWAL})


@dataclass(frozen=True, slots=True, kw_only=True)
class LedgerEntry:
    """One immutable movement of money (persisted in the ``transactions`` table).

    ``amount`` is signed tiyin: positive credits the user, negative debits them.
    ``idempotency_key`` makes posting safe to retry: posting the same key twice applies once.
    """

    user_id: UserId
    amount: int
    kind: EntryKind
    idempotency_key: str
    description: str = ""
    deposit_id: DepositId | None = None
    bot_id: BotId | None = None
    # Set by persistence when the entry is posted:
    id: LedgerEntryId | None = None
    balance_after: Money | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if isinstance(self.amount, bool) or not isinstance(self.amount, int) or self.amount == 0:
            raise ValidationError("ledger entry amount must be a non-zero int")
        if self.kind.is_credit and self.amount < 0:
            raise ValidationError(f"{self.kind} must be a credit")
        if self.kind.is_debit and self.amount > 0:
            raise ValidationError(f"{self.kind} must be a debit")
        if not _IDEMPOTENCY_KEY.match(self.idempotency_key):
            raise ValidationError(f"malformed idempotency key: {self.idempotency_key!r}")
        if self.kind is EntryKind.DEPOSIT and self.deposit_id is None:
            raise ValidationError("deposit entries must reference a deposit")

    @classmethod
    def credit(
        cls,
        *,
        user_id: UserId,
        amount: Money,
        kind: EntryKind,
        key: str,
        description: str = "",
        deposit_id: DepositId | None = None,
        bot_id: BotId | None = None,
    ) -> Self:
        return cls(
            user_id=user_id,
            amount=amount.tiyin,
            kind=kind,
            idempotency_key=key,
            description=description,
            deposit_id=deposit_id,
            bot_id=bot_id,
        )

    @classmethod
    def debit(
        cls,
        *,
        user_id: UserId,
        amount: Money,
        kind: EntryKind,
        key: str,
        description: str = "",
        bot_id: BotId | None = None,
    ) -> Self:
        return cls(
            user_id=user_id,
            amount=-amount.tiyin,
            kind=kind,
            idempotency_key=key,
            description=description,
            bot_id=bot_id,
        )

    @property
    def is_credit(self) -> bool:
        return self.amount > 0


# ---------------------------------------------------------------------------- deposits


class PaymentProvider(StrEnum):
    CHECKOUT = "checkout"  # Checkout.uz: Click, Payme, Plum
    HUMO = "humo"  # HUMO card transfer matched by unique amount


class DepositStatus(StrEnum):
    PENDING = "pending"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    EXPIRED = "expired"


@dataclass(slots=True, kw_only=True)
class Deposit:
    """A user's request to top up their balance through an external provider.

    The amount is fixed when the deposit is created. Provider callbacks are checked against it,
    and the client never supplies the amount being credited (ANALYSIS.md §3.1, item 3).
    """

    id: DepositId
    user_id: UserId
    provider: PaymentProvider
    amount: Money
    status: DepositStatus
    created_at: datetime
    expires_at: datetime
    external_id: str | None = None
    paid_at: datetime | None = None
    failure_reason: str | None = None

    @classmethod
    def create(
        cls,
        *,
        user_id: UserId,
        provider: PaymentProvider,
        amount: Money,
        now: datetime,
        ttl: timedelta,
    ) -> Self:
        if amount.is_zero:
            raise ValidationError("deposit amount must be positive")
        if ttl <= timedelta(0):
            raise ValidationError("deposit ttl must be positive")
        _require_aware(now)
        return cls(
            id=DepositId(uuid4()),
            user_id=user_id,
            provider=provider,
            amount=amount,
            status=DepositStatus.PENDING,
            created_at=now,
            expires_at=now + ttl,
        )

    @property
    def idempotency_key(self) -> str:
        """Key of the ledger entry this deposit produces; one deposit credits at most once."""
        return f"deposit:{self.id}"

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at

    def attach_external_id(self, external_id: str) -> None:
        """Record the provider's invoice/transaction id (e.g. a Checkout.uz invoice)."""
        self._require_status(DepositStatus.PENDING)
        if self.external_id not in (None, external_id):
            raise InvalidStateTransitionError("deposit already has a different external id")
        self.external_id = external_id

    def mark_succeeded(self, *, paid_amount: Money, now: datetime, external_id: str | None) -> None:
        """Accept a confirmed payment.

        Expired deposits are still accepted: if the provider confirms that money moved, the
        user must be credited. Expiry only stops *new* payments from being matched.
        """
        if self.status not in (DepositStatus.PENDING, DepositStatus.EXPIRED):
            raise InvalidStateTransitionError(f"cannot succeed a {self.status} deposit")
        if paid_amount != self.amount:
            raise AmountMismatchError(f"expected {self.amount.tiyin}, got {paid_amount.tiyin}")
        if external_id is not None:
            if self.external_id not in (None, external_id):
                raise InvalidStateTransitionError("payment references a different external id")
            self.external_id = external_id
        self.status = DepositStatus.SUCCEEDED
        self.paid_at = now

    def mark_failed(self, reason: str) -> None:
        self._require_status(DepositStatus.PENDING)
        self.status = DepositStatus.FAILED
        self.failure_reason = reason[:255]

    def expire(self, now: datetime) -> None:
        self._require_status(DepositStatus.PENDING)
        if not self.is_expired(now):
            raise InvalidStateTransitionError("deposit has not reached its expiry time")
        self.status = DepositStatus.EXPIRED

    def ensure_payable(self, now: datetime) -> None:
        """Guard for flows that are about to show payment details to the user."""
        self._require_status(DepositStatus.PENDING)
        if self.is_expired(now):
            raise DepositExpiredError

    def _require_status(self, expected: DepositStatus) -> None:
        if self.status is not expected:
            raise InvalidStateTransitionError(f"deposit is {self.status}, expected {expected}")


def _require_aware(dt: datetime) -> None:
    if dt.tzinfo is None:
        raise ValidationError("datetimes must be timezone-aware (UTC)")
