from __future__ import annotations

from ebuilder.application.payments.policy import (
    CHECKOUT_LIMITS,
    DepositAmountOutOfRangeError,
)
from ebuilder.domain.shared.errors import DomainError
from ebuilder.presentation.telegram.platform.texts import TEXTS, t


def error_text(lang: str, exc: Exception) -> str:
    """User-facing message for an exception; unknown errors get a generic message."""
    if isinstance(exc, DepositAmountOutOfRangeError):
        return t(
            lang,
            "error.deposit_amount_out_of_range",
            min=CHECKOUT_LIMITS.minimum,
            max=CHECKOUT_LIMITS.maximum,
        )
    if isinstance(exc, DomainError) and f"error.{exc.code}" in TEXTS["uz"]:
        return t(lang, f"error.{exc.code}")
    return t(lang, "error.generic")
