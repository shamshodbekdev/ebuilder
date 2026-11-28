"""Movie-code template ("kino"): movies, one-time access codes and purchases.

Every movie has a short public code (``125``) that the owner advertises. Free movies are sent
to anyone who sends the code. Paid movies need a one-time access code (``K7QX-3M9P-HT2W``),
issued after a purchase or by the owner; redeeming it unlocks the movie for that user for
good, so they can re-request it by its public code later.

Access codes are 12 symbols of Crockford base32: 60 random bits. At Telegram's rate limits a
guessing attack would need millions of years per hit, so no attempt counter is needed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, NewType
from uuid import UUID

from ebuilder.domain.shared.errors import (
    DomainError,
    InvalidStateTransitionError,
    NotFoundError,
    ValidationError,
)
from ebuilder.domain.shared.money import Money

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.domain.bots.entities import BotId

MovieId = NewType("MovieId", int)
AccessCodeId = NewType("AccessCodeId", int)
PurchaseId = NewType("PurchaseId", UUID)

MIN_PRICE = Money.from_uzs(1_000)
MAX_PRICE = Money.from_uzs(10_000_000)
MAX_TITLE = 200
MAX_PUBLIC_CODE = 999_999

ACCESS_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"  # Crockford: no I, L, O, U
ACCESS_CODE_LENGTH = 12
_LOOKALIKES = str.maketrans({"O": "0", "I": "1", "L": "1"})
_SEPARATORS = str.maketrans("", "", " -_")
_PUBLIC_CODE = re.compile(r"^\d{1,6}$")


class MediaKind(StrEnum):
    VIDEO = "video"
    DOCUMENT = "document"  # large files that owners upload "as a file"


class CodeSource(StrEnum):
    ADMIN = "admin"
    PURCHASE = "purchase"


class AccessCodeStatus(StrEnum):
    ISSUED = "issued"
    REDEEMED = "redeemed"
    REVOKED = "revoked"


class PurchaseStatus(StrEnum):
    PENDING = "pending"
    PAID = "paid"
    FAILED = "failed"
    EXPIRED = "expired"


class MovieNotFoundError(NotFoundError):
    code = "movie.not_found"


class InvalidAccessCodeError(DomainError):
    """Unknown or revoked code. Deliberately the same error for both."""

    code = "movie.invalid_code"


class AccessCodeUsedError(DomainError):
    code = "movie.code_used"


class _MovieError(DomainError):
    """Carries the movie, so the caller can simply send it instead of selling it."""

    def __init__(self, movie: Movie | None = None) -> None:
        super().__init__()
        self.movie = movie


class MovieIsFreeError(_MovieError):
    code = "movie.free"


class MovieAlreadyOwnedError(_MovieError):
    code = "movie.already_owned"


class PaymentsNotConfiguredError(DomainError):
    code = "movie.payments_not_configured"


class PaymentsUnavailableError(DomainError):
    code = "movie.payments_unavailable"


def validate_price(price: Money | None) -> None:
    if price is not None and not MIN_PRICE <= price <= MAX_PRICE:
        raise ValidationError(f"price must be between {MIN_PRICE} and {MAX_PRICE}")


def parse_public_code(text: str | None) -> int | None:
    value = (text or "").strip()
    if not _PUBLIC_CODE.match(value):
        return None
    code = int(value)
    return code if code > 0 else None


def normalize_access_code(text: str | None) -> str | None:
    """Canonical form of a user-typed access code, or None if it cannot be one.

    Case, separators and look-alike letters (O/0, I/L/1) are forgiven, as people retype codes.
    """
    value = (text or "").upper().translate(_SEPARATORS).translate(_LOOKALIKES)
    if len(value) != ACCESS_CODE_LENGTH or any(c not in ACCESS_CODE_ALPHABET for c in value):
        return None
    return value


def format_access_code(code: str) -> str:
    return "-".join(code[i : i + 4] for i in range(0, len(code), 4))


@dataclass(slots=True, kw_only=True)
class Movie:
    bot_id: BotId
    code: int
    title: str
    file_id: str
    media_kind: MediaKind
    price: Money | None = None  # None: free
    id: MovieId | None = None
    created_at: datetime | None = None
    deleted_at: datetime | None = None

    def __post_init__(self) -> None:
        self.title = self.title.strip()
        if not 1 <= len(self.title) <= MAX_TITLE:
            raise ValidationError(f"title must be 1..{MAX_TITLE} characters")
        if not 0 < self.code <= MAX_PUBLIC_CODE:
            raise ValidationError("public code out of range")
        if not self.file_id:
            raise ValidationError("file_id is required")
        validate_price(self.price)

    @property
    def is_free(self) -> bool:
        return self.price is None

    @property
    def is_available(self) -> bool:
        return self.deleted_at is None

    def set_price(self, price: Money | None) -> None:
        validate_price(price)
        self.price = price

    def delete(self, now: datetime) -> None:
        if self.deleted_at is None:
            self.deleted_at = now


@dataclass(slots=True, kw_only=True)
class AccessCode:
    bot_id: BotId
    movie_id: MovieId
    # Keyed hash of the canonical code: lookups never need the plaintext.
    digest: str
    # The code encrypted at rest, so its rightful holder can be shown it again.
    ciphertext: bytes
    source: CodeSource
    status: AccessCodeStatus = AccessCodeStatus.ISSUED
    issued_to: int | None = None  # buyer, for purchased codes
    redeemed_by: int | None = None
    redeemed_at: datetime | None = None
    id: AccessCodeId | None = None
    created_at: datetime | None = None

    def redeem(self, telegram_user_id: int, now: datetime) -> bool:
        """Consume the code for this user. Returns False if they had already redeemed it."""
        if self.status is AccessCodeStatus.REVOKED:
            raise InvalidAccessCodeError
        if self.status is AccessCodeStatus.REDEEMED:
            if self.redeemed_by == telegram_user_id:
                return False
            raise AccessCodeUsedError
        self.status = AccessCodeStatus.REDEEMED
        self.redeemed_by, self.redeemed_at = telegram_user_id, now
        return True

    def revoke(self) -> bool:
        if self.status is not AccessCodeStatus.ISSUED:
            return False
        self.status = AccessCodeStatus.REVOKED
        return True


@dataclass(slots=True, kw_only=True)
class MoviePurchase:
    id: PurchaseId
    bot_id: BotId
    movie_id: MovieId
    buyer_telegram_id: int
    amount: Money  # copied from the movie when the purchase starts; never from the client
    expires_at: datetime
    status: PurchaseStatus = PurchaseStatus.PENDING
    external_id: str | None = None
    pay_url: str | None = None
    paid_at: datetime | None = None
    access_code_id: AccessCodeId | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        validate_price(self.amount)

    def is_open(self, now: datetime) -> bool:
        return self.status is PurchaseStatus.PENDING and now < self.expires_at

    def attach_invoice(self, external_id: str, pay_url: str) -> None:
        self._require_pending()
        self.external_id, self.pay_url = external_id, pay_url

    def mark_paid(self, now: datetime, access_code_id: AccessCodeId) -> None:
        self._require_pending()
        if self.external_id is None:
            raise InvalidStateTransitionError("purchase has no invoice")
        self.status = PurchaseStatus.PAID
        self.paid_at, self.access_code_id = now, access_code_id

    def mark_failed(self) -> None:
        self._require_pending()
        self.status = PurchaseStatus.FAILED

    def mark_expired(self) -> None:
        self._require_pending()
        self.status = PurchaseStatus.EXPIRED

    def _require_pending(self) -> None:
        if self.status is not PurchaseStatus.PENDING:
            raise InvalidStateTransitionError(f"purchase is {self.status}")


@dataclass(frozen=True, slots=True)
class CodeCounts:
    issued: int = 0
    redeemed: int = 0
    revoked: int = 0


@dataclass(frozen=True, slots=True)
class SalesSummary:
    paid: int
    revenue: Money


@dataclass(slots=True, kw_only=True)
class PaymentAccount:
    """A bot owner's own Checkout.uz shop: buyers pay the owner directly, not eBuilder."""

    bot_id: BotId
    api_key_ciphertext: bytes
    key_fingerprint: str
    updated_at: datetime | None = None
