"""Money value object.

Amounts are integers in tiyin (1 UZS = 100 tiyin), matching how Uzbek payment providers report
amounts. Integer arithmetic makes rounding errors impossible, and a single currency keeps the
type simple. If multi-currency support is ever needed, add a currency field here, not floats.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Self

from ebuilder.domain.shared.errors import ValidationError

TIYIN_PER_UZS = 100


class NegativeMoneyError(ValidationError):
    code = "negative_money"


@dataclass(frozen=True, slots=True, order=True)
class Money:
    """A non-negative amount of UZS, stored in tiyin."""

    tiyin: int

    def __post_init__(self) -> None:
        # bool is an int subclass; reject it explicitly so Money(True) cannot slip through.
        if not isinstance(self.tiyin, int) or isinstance(self.tiyin, bool):
            raise ValidationError(f"money must be an int amount of tiyin, got {self.tiyin!r}")
        if self.tiyin < 0:
            raise NegativeMoneyError(f"money cannot be negative: {self.tiyin}")

    @classmethod
    def zero(cls) -> Self:
        return cls(0)

    @classmethod
    def from_uzs(cls, uzs: int) -> Self:
        return cls(uzs * TIYIN_PER_UZS)

    @property
    def is_zero(self) -> bool:
        return self.tiyin == 0

    def __add__(self, other: Money) -> Money:
        return Money(self.tiyin + other.tiyin)

    def __sub__(self, other: Money) -> Money:
        """Subtract; raises ``NegativeMoneyError`` instead of producing a negative amount."""
        return Money(self.tiyin - other.tiyin)

    def __mul__(self, factor: int) -> Money:
        return Money(self.tiyin * factor)

    def format_uzs(self) -> str:
        """Human-readable amount, e.g. ``50 000 UZS`` or ``1 250.50 UZS``."""
        uzs, rest = divmod(self.tiyin, TIYIN_PER_UZS)
        whole = f"{uzs:,}".replace(",", " ")
        return f"{whole}.{rest:02d} UZS" if rest else f"{whole} UZS"

    def __str__(self) -> str:
        return self.format_uzs()
