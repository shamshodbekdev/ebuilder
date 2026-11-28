"""In-memory fakes for the movie-code template's ports (wired into ``FakeUnitOfWork``)."""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import TYPE_CHECKING

from ebuilder.application.ports.movies import (
    DuplicateMovieCodeError,
    DuplicatePendingPurchaseError,
    NewAccessCode,
)
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    AccessCode,
    AccessCodeId,
    AccessCodeStatus,
    CodeCounts,
    Movie,
    MovieId,
    MoviePurchase,
    PaymentAccount,
    PurchaseId,
    PurchaseStatus,
    SalesSummary,
)
from tests.fakes import FakeCheckoutGateway

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.domain.bots.entities import BotId
    from tests.fakes import _State


class FakeMovies:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def next_code(self, bot_id: BotId) -> int:
        return max((m.code for m in self._s.movies.values() if m.bot_id == bot_id), default=0) + 1

    async def add(self, movie: Movie) -> Movie:
        if any(m.bot_id == movie.bot_id and m.code == movie.code for m in self._s.movies.values()):
            raise DuplicateMovieCodeError("conflict")
        stored = replace(movie, id=MovieId(len(self._s.movies) + 1))
        self._s.movies[stored.id] = stored  # type: ignore[index]
        return copy.deepcopy(stored)

    async def get(self, bot_id: BotId, movie_id: MovieId) -> Movie | None:
        movie = self._s.movies.get(movie_id)
        return copy.deepcopy(movie) if movie and movie.bot_id == bot_id else None

    async def by_code(self, bot_id: BotId, code: int) -> Movie | None:
        for m in self._s.movies.values():
            if m.bot_id == bot_id and m.code == code:
                return copy.deepcopy(m)
        return None

    def _available(self, bot_id: BotId) -> list[Movie]:
        mine = [m for m in self._s.movies.values() if m.bot_id == bot_id and m.is_available]
        return sorted(mine, key=lambda m: -(m.id or 0))

    async def list_available(self, bot_id: BotId, *, offset: int, limit: int) -> Sequence[Movie]:
        return copy.deepcopy(self._available(bot_id)[offset : offset + limit])

    async def count_available(self, bot_id: BotId) -> int:
        return len(self._available(bot_id))

    async def save(self, movie: Movie) -> None:
        assert movie.id in self._s.movies
        self._s.movies[movie.id] = copy.deepcopy(movie)


class FakeAccessCodes:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def add_many(self, codes: Sequence[AccessCode]) -> Sequence[AccessCode]:
        out = []
        for code in codes:
            if any(
                c.bot_id == code.bot_id and c.digest == code.digest
                for c in self._s.access_codes.values()
            ):
                raise AssertionError("digest collision")
            stored = replace(code, id=AccessCodeId(len(self._s.access_codes) + 1))
            self._s.access_codes[stored.id] = stored  # type: ignore[index]
            out.append(copy.deepcopy(stored))
        return out

    async def get(self, code_id: AccessCodeId) -> AccessCode | None:
        return copy.deepcopy(self._s.access_codes.get(code_id))

    async def by_digest(
        self, bot_id: BotId, digest: str, *, for_update: bool = False
    ) -> AccessCode | None:
        for c in self._s.access_codes.values():
            if c.bot_id == bot_id and c.digest == digest:
                return copy.deepcopy(c)
        return None

    async def save(self, code: AccessCode) -> None:
        assert code.id in self._s.access_codes
        self._s.access_codes[code.id] = copy.deepcopy(code)

    async def has_redeemed(self, bot_id: BotId, movie_id: MovieId, telegram_user_id: int) -> bool:
        return any(
            c.bot_id == bot_id
            and c.movie_id == movie_id
            and c.redeemed_by == telegram_user_id
            and c.status is AccessCodeStatus.REDEEMED
            for c in self._s.access_codes.values()
        )

    def _of(self, bot_id: BotId, movie_id: MovieId) -> list[AccessCode]:
        return [
            c
            for c in self._s.access_codes.values()
            if c.bot_id == bot_id and c.movie_id == movie_id
        ]

    async def counts(self, bot_id: BotId, movie_id: MovieId) -> CodeCounts:
        statuses = [c.status for c in self._of(bot_id, movie_id)]
        return CodeCounts(
            issued=statuses.count(AccessCodeStatus.ISSUED),
            redeemed=statuses.count(AccessCodeStatus.REDEEMED),
            revoked=statuses.count(AccessCodeStatus.REVOKED),
        )

    async def revoke_unused(self, bot_id: BotId, movie_id: MovieId) -> int:
        return sum(c.revoke() for c in self._of(bot_id, movie_id))

    async def redeemed_count(self, bot_id: BotId) -> int:
        return sum(
            1
            for c in self._s.access_codes.values()
            if c.bot_id == bot_id and c.status is AccessCodeStatus.REDEEMED
        )


class FakePurchases:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def add(self, purchase: MoviePurchase) -> None:
        if await self.pending_for(purchase.bot_id, purchase.buyer_telegram_id, purchase.movie_id):
            raise DuplicatePendingPurchaseError("conflict")
        self._s.purchases[purchase.id] = copy.deepcopy(purchase)

    async def get(
        self, purchase_id: PurchaseId, *, for_update: bool = False
    ) -> MoviePurchase | None:
        return copy.deepcopy(self._s.purchases.get(purchase_id))

    async def pending_for(
        self, bot_id: BotId, buyer_telegram_id: int, movie_id: MovieId
    ) -> MoviePurchase | None:
        for p in self._s.purchases.values():
            if (p.bot_id, p.buyer_telegram_id, p.movie_id, p.status) == (
                bot_id,
                buyer_telegram_id,
                movie_id,
                PurchaseStatus.PENDING,
            ):
                return copy.deepcopy(p)
        return None

    async def save(self, purchase: MoviePurchase) -> None:
        assert purchase.id in self._s.purchases
        self._s.purchases[purchase.id] = copy.deepcopy(purchase)

    async def sales(self, bot_id: BotId) -> SalesSummary:
        paid = [
            p
            for p in self._s.purchases.values()
            if p.bot_id == bot_id and p.status is PurchaseStatus.PAID
        ]
        return SalesSummary(len(paid), Money(sum(p.amount.tiyin for p in paid)))


class FakePaymentAccounts:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def get(self, bot_id: BotId) -> PaymentAccount | None:
        return copy.deepcopy(self._s.payment_accounts.get(bot_id))

    async def put(self, account: PaymentAccount) -> None:
        self._s.payment_accounts[account.bot_id] = copy.deepcopy(account)

    async def delete(self, bot_id: BotId) -> bool:
        return self._s.payment_accounts.pop(bot_id, None) is not None


class FakeVault:
    """Predictable codes ("TEST00000001", ...); digest and "encryption" are reversible."""

    def __init__(self) -> None:
        self.issued = 0

    def new_code(self) -> NewAccessCode:
        self.issued += 1
        code = f"TEST{self.issued:08d}"
        return NewAccessCode(plaintext=code, digest=self.digest(code), ciphertext=code.encode())

    def digest(self, canonical_code: str) -> str:
        return f"d:{canonical_code}"

    def reveal(self, ciphertext: bytes) -> str:
        return ciphertext.decode()


class FakeMerchants:
    """One scriptable Checkout.uz shop per API key."""

    def __init__(self) -> None:
        self.shops: dict[str, FakeCheckoutGateway] = {}
        self.return_urls: list[str | None] = []

    def shop(self, api_key: str) -> FakeCheckoutGateway:
        return self.shops.setdefault(api_key, FakeCheckoutGateway())

    def for_merchant(self, api_key: str, *, return_url: str | None) -> FakeCheckoutGateway:
        self.return_urls.append(return_url)
        return self.shop(api_key)
