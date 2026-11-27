from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from ebuilder.domain.billing.entities import (
    AmountMismatchError,
    Deposit,
    DepositExpiredError,
    DepositStatus,
    PaymentProvider,
)
from ebuilder.domain.shared.errors import InvalidStateTransitionError, ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserId

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
TTL = timedelta(minutes=15)


def make(amount: int = 5_000_000) -> Deposit:
    return Deposit.create(
        user_id=UserId(1),
        provider=PaymentProvider.CHECKOUT,
        amount=Money(amount),
        now=NOW,
        ttl=TTL,
    )


def test_create_sets_pending_and_expiry() -> None:
    d = make()
    assert d.status is DepositStatus.PENDING
    assert d.expires_at == NOW + TTL
    assert d.idempotency_key == f"deposit:{d.id}"


def test_create_validates_input() -> None:
    with pytest.raises(ValidationError):
        make(amount=0)
    with pytest.raises(ValidationError):
        Deposit.create(
            user_id=UserId(1),
            provider=PaymentProvider.HUMO,
            amount=Money(1),
            now=NOW.replace(tzinfo=None),
            ttl=TTL,
        )
    with pytest.raises(ValidationError):
        Deposit.create(
            user_id=UserId(1),
            provider=PaymentProvider.HUMO,
            amount=Money(1),
            now=NOW,
            ttl=timedelta(0),
        )


def test_succeed_with_exact_amount() -> None:
    d = make()
    d.mark_succeeded(paid_amount=Money(5_000_000), now=NOW, external_id="inv-1")
    assert d.status is DepositStatus.SUCCEEDED
    assert d.paid_at == NOW
    assert d.external_id == "inv-1"


def test_amount_mismatch_is_rejected_and_state_unchanged() -> None:
    d = make()
    with pytest.raises(AmountMismatchError):
        d.mark_succeeded(paid_amount=Money(4_999_999), now=NOW, external_id=None)
    assert d.status is DepositStatus.PENDING


def test_cannot_succeed_twice() -> None:
    d = make()
    d.mark_succeeded(paid_amount=d.amount, now=NOW, external_id=None)
    with pytest.raises(InvalidStateTransitionError):
        d.mark_succeeded(paid_amount=d.amount, now=NOW, external_id=None)


def test_late_payment_on_expired_deposit_is_accepted() -> None:
    d = make()
    d.expire(NOW + TTL)
    d.mark_succeeded(paid_amount=d.amount, now=NOW + 2 * TTL, external_id=None)
    assert d.status is DepositStatus.SUCCEEDED


def test_failed_deposit_cannot_succeed() -> None:
    d = make()
    d.mark_failed("cancelled by user")
    with pytest.raises(InvalidStateTransitionError):
        d.mark_succeeded(paid_amount=d.amount, now=NOW, external_id=None)


def test_external_id_cannot_be_swapped() -> None:
    d = make()
    d.attach_external_id("inv-1")
    d.attach_external_id("inv-1")  # idempotent
    with pytest.raises(InvalidStateTransitionError):
        d.attach_external_id("inv-2")
    with pytest.raises(InvalidStateTransitionError):
        d.mark_succeeded(paid_amount=d.amount, now=NOW, external_id="inv-2")


def test_expire_only_after_deadline() -> None:
    d = make()
    with pytest.raises(InvalidStateTransitionError):
        d.expire(NOW + TTL - timedelta(seconds=1))
    d.expire(NOW + TTL)
    assert d.status is DepositStatus.EXPIRED


def test_ensure_payable() -> None:
    d = make()
    d.ensure_payable(NOW)
    with pytest.raises(DepositExpiredError):
        d.ensure_payable(NOW + TTL)


def test_failure_reason_is_truncated() -> None:
    d = make()
    d.mark_failed("x" * 1000)
    assert d.failure_reason is not None
    assert len(d.failure_reason) == 255
