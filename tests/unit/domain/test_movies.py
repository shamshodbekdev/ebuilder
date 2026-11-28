from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.errors import InvalidStateTransitionError, ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    AccessCode,
    AccessCodeId,
    AccessCodeStatus,
    AccessCodeUsedError,
    CodeSource,
    InvalidAccessCodeError,
    MediaKind,
    Movie,
    MovieId,
    MoviePurchase,
    PurchaseId,
    PurchaseStatus,
    format_access_code,
    normalize_access_code,
    parse_public_code,
)

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
BOT = BotId(uuid4())


@pytest.mark.parametrize(
    ("typed", "canonical"),
    [
        ("K7QX3M9PHT2W", "K7QX3M9PHT2W"),
        ("k7qx-3m9p-ht2w", "K7QX3M9PHT2W"),
        (" K7QX 3M9P HT2W ", "K7QX3M9PHT2W"),
        ("O1IL-0000-0000", "011100000000"),  # look-alikes are forgiven
        ("TEST_0000_0001", "TEST00000001"),
    ],
)
def test_access_codes_are_normalized(typed: str, canonical: str) -> None:
    assert normalize_access_code(typed) == canonical


@pytest.mark.parametrize(
    "typed", [None, "", "125", "K7QX3M9PHT2", "K7QX3M9PHT2WX", "K7QX3M9PHT2U", "<b>K7QX3M9P</b>"]
)
def test_not_access_codes(typed: str | None) -> None:
    assert normalize_access_code(typed) is None


def test_format_access_code() -> None:
    assert format_access_code("K7QX3M9PHT2W") == "K7QX-3M9P-HT2W"


@pytest.mark.parametrize(
    ("text", "code"),
    [("125", 125), (" 7 ", 7), ("000125", 125), ("0", None), ("1234567", None), ("12a", None)],
)
def test_public_codes(text: str, code: int | None) -> None:
    assert parse_public_code(text) == code


def movie(**kw: object) -> Movie:
    fields: dict[str, object] = {
        "bot_id": BOT,
        "code": 1,
        "title": "Film",
        "file_id": "f",
        "media_kind": MediaKind.VIDEO,
    }
    return Movie(**{**fields, **kw})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "bad",
    [
        {"title": "  "},
        {"title": "x" * 201},
        {"code": 0},
        {"code": 1_000_000},
        {"file_id": ""},
        {"price": Money.from_uzs(999)},
        {"price": Money.from_uzs(10_000_001)},
    ],
)
def test_movie_validation(bad: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        movie(**bad)


def test_movie_price_and_deletion() -> None:
    m = movie(title="  Avatar  ")
    assert m.title == "Avatar"
    assert m.is_free
    m.set_price(Money.from_uzs(15_000))
    assert not m.is_free
    with pytest.raises(ValidationError):
        m.set_price(Money.from_uzs(1))
    m.delete(NOW)
    m.delete(NOW + timedelta(days=1))
    assert m.deleted_at == NOW
    assert not m.is_available


def code() -> AccessCode:
    return AccessCode(
        bot_id=BOT, movie_id=MovieId(1), digest="d", ciphertext=b"c", source=CodeSource.ADMIN
    )


def test_code_is_one_time() -> None:
    c = code()
    assert c.redeem(7, NOW) is True
    assert (c.status, c.redeemed_by, c.redeemed_at) == (AccessCodeStatus.REDEEMED, 7, NOW)
    assert c.redeem(7, NOW + timedelta(hours=1)) is False  # the holder may re-watch
    assert c.redeemed_at == NOW
    with pytest.raises(AccessCodeUsedError):
        c.redeem(8, NOW)


def test_revoked_code_is_invalid() -> None:
    c = code()
    assert c.revoke() is True
    assert c.revoke() is False
    with pytest.raises(InvalidAccessCodeError):
        c.redeem(7, NOW)


def test_redeemed_code_cannot_be_revoked() -> None:
    c = code()
    c.redeem(7, NOW)
    assert c.revoke() is False
    assert c.status is AccessCodeStatus.REDEEMED


def purchase() -> MoviePurchase:
    return MoviePurchase(
        id=PurchaseId(uuid4()),
        bot_id=BOT,
        movie_id=MovieId(1),
        buyer_telegram_id=7,
        amount=Money.from_uzs(15_000),
        expires_at=NOW + timedelta(hours=1),
    )


def test_purchase_lifecycle() -> None:
    p = purchase()
    assert p.is_open(NOW)
    assert not p.is_open(NOW + timedelta(hours=1))
    with pytest.raises(InvalidStateTransitionError):
        p.mark_paid(NOW, AccessCodeId(1))  # no invoice yet
    p.attach_invoice("ext", "https://pay")
    p.mark_paid(NOW, AccessCodeId(1))
    assert (p.status, p.access_code_id) == (PurchaseStatus.PAID, 1)
    for transition in (p.mark_failed, p.mark_expired):
        with pytest.raises(InvalidStateTransitionError):
            transition()
    with pytest.raises(InvalidStateTransitionError):
        p.attach_invoice("other", "https://other")


def test_purchase_amount_is_validated() -> None:
    with pytest.raises(ValidationError):
        MoviePurchase(
            id=PurchaseId(uuid4()),
            bot_id=BOT,
            movie_id=MovieId(1),
            buyer_telegram_id=7,
            amount=Money.from_uzs(10),
            expires_at=NOW,
        )
