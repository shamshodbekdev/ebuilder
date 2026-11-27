from __future__ import annotations

from decimal import Decimal

from humo_auto_pay import Card, Transaction

from ebuilder.application.payments.match_humo_payment import (
    HumoPaymentReceived,
    MatchOutcome,
    MatchResult,
)
from ebuilder.domain.shared.money import Money
from ebuilder.infrastructure.payments.humo_listener import HumoPaymentHandler, to_payment_event


def tx(amount: str = "50017.00", currency: str = "UZS", message_id: int | None = 10) -> Transaction:
    return Transaction(
        amount=Decimal(amount),
        currency=currency,
        card=Card("9860123412341234"),
        message_id=message_id,
    )


def test_converts_uzs_to_tiyin() -> None:
    event = to_payment_event(tx("50017.50"))
    assert event == HumoPaymentReceived(amount=Money(5_001_750), card_last4="1234", message_id=10)


def test_rejects_what_must_not_be_auto_credited() -> None:
    assert to_payment_event(tx(currency="USD")) is None
    assert to_payment_event(tx(message_id=None)) is None
    assert to_payment_event(tx("0")) is None
    assert to_payment_event(tx("1.001")) is None


async def test_transient_failures_are_retried_until_success() -> None:
    calls: list[HumoPaymentReceived] = []
    sleeps: list[float] = []

    async def flaky(event: HumoPaymentReceived) -> MatchResult:
        calls.append(event)
        if len(calls) < 3:
            raise ConnectionError("db restarting")
        return MatchResult(MatchOutcome.CREDITED)

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    await HumoPaymentHandler(flaky, retry_delays=(1, 2, 5), sleep=fake_sleep)(tx())
    assert len(calls) == 3
    assert sleeps == [1, 2]


async def test_gives_up_after_schedule_without_raising() -> None:
    attempts = 0

    async def broken(event: HumoPaymentReceived) -> MatchResult:
        nonlocal attempts
        attempts += 1
        raise ConnectionError("db down")

    async def no_sleep(_: float) -> None:
        return None

    await HumoPaymentHandler(broken, retry_delays=(1, 1), sleep=no_sleep)(tx())
    assert attempts == 3


async def test_ignored_transactions_never_reach_the_use_case() -> None:
    async def must_not_run(event: HumoPaymentReceived) -> MatchResult:
        raise AssertionError("should not be called")

    await HumoPaymentHandler(must_not_run)(tx(currency="USD"))
