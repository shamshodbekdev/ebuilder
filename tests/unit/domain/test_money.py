from __future__ import annotations

import pytest

from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.shared.money import Money, NegativeMoneyError


def test_from_uzs_converts_to_tiyin() -> None:
    assert Money.from_uzs(50_000).tiyin == 5_000_000


@pytest.mark.parametrize("bad", [-1, 1.5, "100", True, None])
def test_rejects_invalid_amounts(bad: object) -> None:
    with pytest.raises(ValidationError):
        Money(bad)  # type: ignore[arg-type]


def test_negative_is_a_dedicated_error() -> None:
    with pytest.raises(NegativeMoneyError):
        Money(-1)


def test_arithmetic() -> None:
    assert Money(300) + Money(200) == Money(500)
    assert Money(300) - Money(200) == Money(100)
    assert Money(250) * 3 == Money(750)


def test_subtraction_never_goes_negative() -> None:
    with pytest.raises(NegativeMoneyError):
        Money(100) - Money(101)


def test_ordering() -> None:
    assert Money(1) < Money(2)
    assert max(Money(5), Money(3)) == Money(5)


@pytest.mark.parametrize(
    ("tiyin", "text"),
    [(0, "0 UZS"), (5_000_000, "50 000 UZS"), (125_050, "1 250.50 UZS"), (7, "0.07 UZS")],
)
def test_format_uzs(tiyin: int, text: str) -> None:
    assert Money(tiyin).format_uzs() == text
    assert str(Money(tiyin)) == text
