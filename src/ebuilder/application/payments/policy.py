"""Deposit limits and the HUMO unique-amount scheme."""

from __future__ import annotations

import secrets
from dataclasses import dataclass

from ebuilder.domain.shared.errors import DomainError
from ebuilder.domain.shared.money import TIYIN_PER_UZS, Money


class DepositAmountOutOfRangeError(DomainError):
    code = "deposit_amount_out_of_range"


class PaymentProviderDisabledError(DomainError):
    code = "payment_provider_disabled"


@dataclass(frozen=True, slots=True)
class DepositLimits:
    minimum: Money
    maximum: Money

    def check(self, amount: Money) -> None:
        """Validate a requested amount: within limits and a whole number of UZS."""
        if amount.tiyin % TIYIN_PER_UZS:
            raise DepositAmountOutOfRangeError("deposit amount must be whole UZS")
        if not self.minimum <= amount <= self.maximum:
            raise DepositAmountOutOfRangeError(
                f"deposit must be between {self.minimum} and {self.maximum}"
            )


# Checkout.uz v2 accepts 1 000 - 10 000 000 UZS per invoice (create_payment docs).
CHECKOUT_LIMITS = DepositLimits(minimum=Money.from_uzs(1_000), maximum=Money.from_uzs(10_000_000))
# HUMO: same range; the unique tail added below is at most 999 UZS.
HUMO_LIMITS = DepositLimits(minimum=Money.from_uzs(1_000), maximum=Money.from_uzs(10_000_000))

HUMO_MAX_TAIL_UZS = 999


def humo_unique_amount(requested: Money) -> Money:
    """Add a random 1-999 UZS tail so that the transfer amount identifies the deposit.

    HUMO notifications only carry the amount and card, with no comment field, so the amount
    itself must be unique among open deposits. The database enforces this uniqueness; this
    function only proposes a candidate.
    """
    tail = secrets.randbelow(HUMO_MAX_TAIL_UZS) + 1
    return requested + Money.from_uzs(tail)
