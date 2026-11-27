from __future__ import annotations

from uuid import uuid4

import pytest

from ebuilder.domain.billing.entities import DepositId, EntryKind, LedgerEntry
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserId

USER = UserId(1)


def test_credit_factory_produces_positive_amount() -> None:
    entry = LedgerEntry.credit(
        user_id=USER,
        amount=Money(500),
        kind=EntryKind.REFERRAL_BONUS,
        key="referral:42",
    )
    assert entry.amount == 500
    assert entry.is_credit


def test_debit_factory_produces_negative_amount() -> None:
    entry = LedgerEntry.debit(
        user_id=USER, amount=Money(500), kind=EntryKind.BOT_PURCHASE, key="bot_purchase:abc"
    )
    assert entry.amount == -500
    assert not entry.is_credit


@pytest.mark.parametrize(
    ("kind", "amount"),
    [
        (EntryKind.REFUND, -100),
        (EntryKind.REFERRAL_BONUS, -1),
        (EntryKind.BOT_PURCHASE, 100),
        (EntryKind.BOT_RENEWAL, 1),
    ],
)
def test_kind_dictates_sign(kind: EntryKind, amount: int) -> None:
    with pytest.raises(ValidationError):
        LedgerEntry(user_id=USER, amount=amount, kind=kind, idempotency_key="x:1")


@pytest.mark.parametrize("amount", [-5, 5])
def test_adjustment_allows_either_sign(amount: int) -> None:
    entry = LedgerEntry(
        user_id=USER, amount=amount, kind=EntryKind.ADJUSTMENT, idempotency_key="admin:1"
    )
    assert entry.amount == amount


@pytest.mark.parametrize("amount", [0, True, 1.5])
def test_amount_must_be_non_zero_int(amount: object) -> None:
    with pytest.raises(ValidationError):
        LedgerEntry(
            user_id=USER,
            amount=amount,  # type: ignore[arg-type]
            kind=EntryKind.ADJUSTMENT,
            idempotency_key="admin:1",
        )


@pytest.mark.parametrize("key", ["", "nocolon", "UPPER:1", "x:", "x:has space", "x:" + "a" * 101])
def test_malformed_idempotency_keys_are_rejected(key: str) -> None:
    with pytest.raises(ValidationError):
        LedgerEntry(user_id=USER, amount=1, kind=EntryKind.ADJUSTMENT, idempotency_key=key)


def test_deposit_entry_requires_deposit_reference() -> None:
    with pytest.raises(ValidationError):
        LedgerEntry(user_id=USER, amount=1, kind=EntryKind.DEPOSIT, idempotency_key="deposit:1")
    deposit_id = DepositId(uuid4())
    entry = LedgerEntry.credit(
        user_id=USER,
        amount=Money(1),
        kind=EntryKind.DEPOSIT,
        key=f"deposit:{deposit_id}",
        deposit_id=deposit_id,
    )
    assert entry.deposit_id == deposit_id
