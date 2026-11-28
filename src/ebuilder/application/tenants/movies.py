"""Use cases of the movie-code template: the owner's catalog and access codes, and watching."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.movies import DuplicateMovieCodeError
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.tenants.movies import (
    AccessCode,
    CodeSource,
    InvalidAccessCodeError,
    Movie,
    MovieIsFreeError,
    MovieNotFoundError,
    normalize_access_code,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.movies import AccessCodeVault
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.shared.money import Money
    from ebuilder.domain.tenants.movies import CodeCounts, MediaKind, MovieId

log = structlog.get_logger(__name__)

PAGE_SIZE = 10
MAX_CODES_PER_BATCH = 50


async def _available(uow: UnitOfWork, bot_id: BotId, movie_id: MovieId) -> Movie:
    movie = await uow.movies.get(bot_id, movie_id)
    if movie is None or not movie.is_available:
        raise MovieNotFoundError
    return movie


@dataclass(frozen=True, slots=True)
class AddMovieCommand:
    bot_id: BotId
    title: str
    file_id: str
    media_kind: MediaKind
    price: Money | None


class AddMovie:
    """Add a movie under the next free public code."""

    _ATTEMPTS = 3  # codes only collide when two adds race; a retry takes the next one

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, cmd: AddMovieCommand) -> Movie:
        async with self._uow as uow:
            for attempt in range(1, self._ATTEMPTS + 1):
                movie = Movie(
                    bot_id=cmd.bot_id,
                    code=await uow.movies.next_code(cmd.bot_id),
                    title=cmd.title,
                    file_id=cmd.file_id,
                    media_kind=cmd.media_kind,
                    price=cmd.price,
                    created_at=self._clock.now(),
                )
                try:
                    added = await uow.movies.add(movie)
                except DuplicateMovieCodeError:
                    if attempt == self._ATTEMPTS:
                        raise
                    continue
                await uow.commit()
                log.info("movie.added", bot_id=str(cmd.bot_id), code=added.code)
                return added
        raise AssertionError("unreachable")  # pragma: no cover


@dataclass(frozen=True, slots=True)
class MoviePage:
    movies: Sequence[Movie]
    page: int
    pages: int


class ListMovies:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId, page: int = 0) -> MoviePage:
        async with self._uow as uow:
            total = await uow.movies.count_available(bot_id)
            pages = max(1, math.ceil(total / PAGE_SIZE))
            page = min(max(page, 0), pages - 1)
            movies = await uow.movies.list_available(
                bot_id, offset=page * PAGE_SIZE, limit=PAGE_SIZE
            )
        return MoviePage(movies, page, pages)


@dataclass(frozen=True, slots=True)
class MovieCard:
    movie: Movie
    codes: CodeCounts


class GetMovieCard:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId, movie_id: MovieId) -> MovieCard:
        async with self._uow as uow:
            movie = await _available(uow, bot_id, movie_id)
            return MovieCard(movie, await uow.access_codes.counts(bot_id, movie_id))


class SetMoviePrice:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId, movie_id: MovieId, price: Money | None) -> Movie:
        async with self._uow as uow:
            movie = await _available(uow, bot_id, movie_id)
            movie.set_price(price)
            await uow.movies.save(movie)
            await uow.commit()
        return movie


class DeleteMovie:
    """Hide a movie for good. Its unused codes are revoked; its public code is never reused."""

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, bot_id: BotId, movie_id: MovieId) -> None:
        async with self._uow as uow:
            movie = await _available(uow, bot_id, movie_id)
            movie.delete(self._clock.now())
            await uow.movies.save(movie)
            await uow.access_codes.revoke_unused(bot_id, movie_id)
            await uow.commit()
        log.info("movie.deleted", bot_id=str(bot_id), code=movie.code)


@dataclass(frozen=True, slots=True)
class MovieAccess:
    movie: Movie
    unlocked: bool  # free, or this user redeemed a code for it


class OpenMovie:
    """What a user gets for sending a public code."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(
        self, bot_id: BotId, telegram_user_id: int, code: int, *, is_owner: bool = False
    ) -> MovieAccess:
        """``is_owner``: the bot's owner can always watch their own movies."""
        async with self._uow as uow:
            movie = await uow.movies.by_code(bot_id, code)
            if movie is None or not movie.is_available or movie.id is None:
                raise MovieNotFoundError
            unlocked = (
                is_owner
                or movie.is_free
                or await uow.access_codes.has_redeemed(bot_id, movie.id, telegram_user_id)
            )
        return MovieAccess(movie, unlocked)


class GenerateAccessCodes:
    """The owner issues one-time codes for a paid movie (to sell or give away themselves).

    Returns the canonical plaintext codes; this is the only time they are shown.
    """

    def __init__(self, uow: UnitOfWork, vault: AccessCodeVault) -> None:
        self._uow = uow
        self._vault = vault

    async def __call__(self, bot_id: BotId, movie_id: MovieId, count: int) -> list[str]:
        if not 1 <= count <= MAX_CODES_PER_BATCH:
            raise ValidationError(f"count must be 1..{MAX_CODES_PER_BATCH}")
        async with self._uow as uow:
            movie = await _available(uow, bot_id, movie_id)
            if movie.is_free:
                raise MovieIsFreeError
            fresh = [self._vault.new_code() for _ in range(count)]
            await uow.access_codes.add_many(
                [
                    AccessCode(
                        bot_id=bot_id,
                        movie_id=movie_id,
                        digest=c.digest,
                        ciphertext=c.ciphertext,
                        source=CodeSource.ADMIN,
                    )
                    for c in fresh
                ]
            )
            await uow.commit()
        log.info("movie.codes_generated", bot_id=str(bot_id), count=count)
        return [c.plaintext for c in fresh]


class RevokeUnusedCodes:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId, movie_id: MovieId) -> int:
        async with self._uow as uow:
            await _available(uow, bot_id, movie_id)
            revoked = await uow.access_codes.revoke_unused(bot_id, movie_id)
            await uow.commit()
        log.info("movie.codes_revoked", bot_id=str(bot_id), count=revoked)
        return revoked


class RedeemAccessCode:
    """Consume a one-time code and return the movie it unlocks.

    The code row is locked, so two users racing with the same code cannot both win. Redeeming
    a code you already redeemed is allowed (it just returns the movie again).
    """

    def __init__(self, uow: UnitOfWork, vault: AccessCodeVault, clock: Clock) -> None:
        self._uow = uow
        self._vault = vault
        self._clock = clock

    async def __call__(self, bot_id: BotId, telegram_user_id: int, typed: str) -> Movie:
        canonical = normalize_access_code(typed)
        if canonical is None:
            raise InvalidAccessCodeError
        digest = self._vault.digest(canonical)
        async with self._uow as uow:
            code = await uow.access_codes.by_digest(bot_id, digest, for_update=True)
            if code is None:
                log.info("movie.code_rejected", bot_id=str(bot_id))
                raise InvalidAccessCodeError
            movie = await _available(uow, bot_id, code.movie_id)
            if code.redeem(telegram_user_id, self._clock.now()):
                await uow.access_codes.save(code)
                await uow.commit()
                log.info("movie.code_redeemed", bot_id=str(bot_id), code=movie.code)
        return movie


@dataclass(frozen=True, slots=True)
class MovieStats:
    movies: int
    members: int
    redeemed: int
    paid: int
    revenue: Money


class GetMovieStats:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId) -> MovieStats:
        async with self._uow as uow:
            sales = await uow.movie_purchases.sales(bot_id)
            return MovieStats(
                movies=await uow.movies.count_available(bot_id),
                members=await uow.members.count(bot_id),
                redeemed=await uow.access_codes.redeemed_count(bot_id),
                paid=sales.paid,
                revenue=sales.revenue,
            )
