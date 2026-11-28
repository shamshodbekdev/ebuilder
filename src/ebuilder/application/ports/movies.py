"""Ports of the movie-code template."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.application.ports.payments import CheckoutGateway
    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.tenants.movies import (
        AccessCode,
        AccessCodeId,
        CodeCounts,
        Movie,
        MovieId,
        MoviePurchase,
        PaymentAccount,
        PurchaseId,
        SalesSummary,
    )


class DuplicateMovieCodeError(Exception):
    """Raised by ``MovieRepository.add`` when the public code is taken (concurrent add)."""


class DuplicatePendingPurchaseError(Exception):
    """Raised by ``MoviePurchaseRepository.add`` when the buyer already has a pending purchase
    of the movie (e.g. a double tap on "Buy")."""


class MovieRepository(Protocol):
    async def next_code(self, bot_id: BotId) -> int:
        """The smallest public code above every code ever used in the bot (deleted ones too, so
        an advertised code never starts pointing at a different movie)."""
        ...

    async def add(self, movie: Movie) -> Movie: ...

    async def get(self, bot_id: BotId, movie_id: MovieId) -> Movie | None:
        """Scoped to the bot: another bot's movie id is "not found"."""
        ...

    async def by_code(self, bot_id: BotId, code: int) -> Movie | None: ...

    async def list_available(self, bot_id: BotId, *, offset: int, limit: int) -> Sequence[Movie]:
        """Newest first."""
        ...

    async def count_available(self, bot_id: BotId) -> int: ...

    async def save(self, movie: Movie) -> None: ...


class AccessCodeRepository(Protocol):
    async def add_many(self, codes: Sequence[AccessCode]) -> Sequence[AccessCode]: ...

    async def get(self, code_id: AccessCodeId) -> AccessCode | None: ...

    async def by_digest(
        self, bot_id: BotId, digest: str, *, for_update: bool = False
    ) -> AccessCode | None: ...

    async def save(self, code: AccessCode) -> None: ...

    async def has_redeemed(self, bot_id: BotId, movie_id: MovieId, telegram_user_id: int) -> bool:
        """Whether the user unlocked the movie with any code."""
        ...

    async def counts(self, bot_id: BotId, movie_id: MovieId) -> CodeCounts: ...

    async def revoke_unused(self, bot_id: BotId, movie_id: MovieId) -> int: ...

    async def redeemed_count(self, bot_id: BotId) -> int: ...


class MoviePurchaseRepository(Protocol):
    async def add(self, purchase: MoviePurchase) -> None: ...

    async def get(
        self, purchase_id: PurchaseId, *, for_update: bool = False
    ) -> MoviePurchase | None: ...

    async def pending_for(
        self, bot_id: BotId, buyer_telegram_id: int, movie_id: MovieId
    ) -> MoviePurchase | None: ...

    async def save(self, purchase: MoviePurchase) -> None: ...

    async def sales(self, bot_id: BotId) -> SalesSummary: ...


class PaymentAccountRepository(Protocol):
    async def get(self, bot_id: BotId) -> PaymentAccount | None: ...

    async def put(self, account: PaymentAccount) -> None:
        """Insert or replace the bot's account."""
        ...

    async def delete(self, bot_id: BotId) -> bool: ...


@dataclass(frozen=True, slots=True)
class NewAccessCode:
    plaintext: str = field(repr=False)  # canonical form; shown once to its holder
    digest: str
    ciphertext: bytes = field(repr=False)


class AccessCodeVault(Protocol):
    """Creates unguessable access codes and protects them at rest."""

    def new_code(self) -> NewAccessCode: ...

    def digest(self, canonical_code: str) -> str:
        """Keyed hash used to look a typed code up without storing it in plaintext."""
        ...

    def reveal(self, ciphertext: bytes) -> str: ...


class CheckoutGatewayFactory(Protocol):
    """Checkout.uz clients for bot owners' own shops (their money never touches eBuilder)."""

    def for_merchant(self, api_key: str, *, return_url: str | None) -> CheckoutGateway: ...
