from __future__ import annotations

from uuid import uuid4

import pytest

from ebuilder.application.tenants.movies import (
    AddMovie,
    AddMovieCommand,
    DeleteMovie,
    GenerateAccessCodes,
    GetMovieCard,
    GetMovieStats,
    ListMovies,
    OpenMovie,
    RedeemAccessCode,
    RevokeUnusedCodes,
    SetMoviePrice,
)
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    AccessCodeStatus,
    AccessCodeUsedError,
    InvalidAccessCodeError,
    MediaKind,
    Movie,
    MovieIsFreeError,
    MovieNotFoundError,
)
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork
from tests.fakes_movies import FakeVault

BOT = BotId(uuid4())
OTHER_BOT = BotId(uuid4())
PRICE = Money.from_uzs(15_000)


class World:
    def __init__(self) -> None:
        self.db = FakeDatabase()
        self.clock = FakeClock()
        self.vault = FakeVault()

    def uow(self) -> FakeUnitOfWork:
        return FakeUnitOfWork(self.db)

    async def add(self, title: str = "Film", price: Money | None = None, bot: BotId = BOT) -> Movie:
        return await AddMovie(self.uow(), self.clock)(
            AddMovieCommand(bot, title, f"file-{title}", MediaKind.VIDEO, price)
        )

    async def codes(self, movie: Movie, count: int = 1) -> list[str]:
        assert movie.id is not None
        return await GenerateAccessCodes(self.uow(), self.vault)(movie.bot_id, movie.id, count)

    async def redeem(self, user: int, code: str, bot: BotId = BOT) -> Movie:
        return await RedeemAccessCode(self.uow(), self.vault, self.clock)(bot, user, code)

    async def open(self, user: int, code: int, *, owner: bool = False) -> tuple[Movie, bool]:
        access = await OpenMovie(self.uow())(BOT, user, code, is_owner=owner)
        return access.movie, access.unlocked


@pytest.fixture
def world() -> World:
    return World()


async def test_public_codes_are_sequential_per_bot_and_never_reused(world: World) -> None:
    first, second = await world.add("A"), await world.add("B")
    assert (first.code, second.code) == (1, 2)
    assert (await world.add("Other", bot=OTHER_BOT)).code == 1
    assert second.id is not None
    await DeleteMovie(world.uow(), world.clock)(BOT, second.id)
    assert (await world.add("C")).code == 3  # code 2 stays retired


async def test_free_movie_is_open_to_everyone(world: World) -> None:
    await world.add("Free")
    movie, unlocked = await world.open(7, 1)
    assert (movie.title, unlocked) == ("Free", True)


async def test_paid_movie_is_locked_until_a_code_is_redeemed(world: World) -> None:
    paid = await world.add("Paid", PRICE)
    assert (await world.open(7, 1))[1] is False
    assert (await world.open(1000, 1, owner=True))[1] is True  # the owner always can
    [code] = await world.codes(paid)
    assert (await world.redeem(7, code.lower())).title == "Paid"
    assert (await world.open(7, 1))[1] is True
    assert (await world.open(8, 1))[1] is False  # unlocking is per user


async def test_unknown_deleted_and_foreign_movies_are_not_found(world: World) -> None:
    movie = await world.add("Gone")
    await world.add("Foreign", bot=OTHER_BOT)
    with pytest.raises(MovieNotFoundError):
        await world.open(7, 99)
    assert movie.id is not None
    await DeleteMovie(world.uow(), world.clock)(BOT, movie.id)
    with pytest.raises(MovieNotFoundError):
        await world.open(7, 1)
    with pytest.raises(MovieNotFoundError):  # a movie id from another bot
        await GetMovieCard(world.uow())(BOT, next(iter(world.db.state.movies)) + 1)


async def test_code_is_one_time_and_bound_to_its_bot(world: World) -> None:
    paid = await world.add("Paid", PRICE)
    [code] = await world.codes(paid)
    with pytest.raises(InvalidAccessCodeError):
        await world.redeem(7, code, bot=OTHER_BOT)
    await world.redeem(7, code)
    await world.redeem(7, code)  # the holder re-watching is fine
    with pytest.raises(AccessCodeUsedError):
        await world.redeem(8, code)


@pytest.mark.parametrize("typed", ["nonsense", "TEST99999999", "", "125"])
async def test_invalid_codes(world: World, typed: str) -> None:
    paid = await world.add("Paid", PRICE)
    await world.codes(paid)
    with pytest.raises(InvalidAccessCodeError):
        await world.redeem(7, typed)


async def test_revoked_and_deleted_codes_stop_working(world: World) -> None:
    paid = await world.add("Paid", PRICE)
    assert paid.id is not None
    first, second = await world.codes(paid, 2)
    await world.redeem(7, first)
    assert await RevokeUnusedCodes(world.uow())(BOT, paid.id) == 1
    with pytest.raises(InvalidAccessCodeError):
        await world.redeem(8, second)
    card = await GetMovieCard(world.uow())(BOT, paid.id)
    assert (card.codes.issued, card.codes.redeemed, card.codes.revoked) == (0, 1, 1)

    other = await world.add("Other", PRICE)
    assert other.id is not None
    [unused] = await world.codes(other)
    await DeleteMovie(world.uow(), world.clock)(BOT, other.id)
    with pytest.raises(MovieNotFoundError):  # "no longer available", not "wrong code"
        await world.redeem(8, unused)
    revoked = [c for c in world.db.state.access_codes.values() if c.movie_id == other.id]
    assert [c.status for c in revoked] == [AccessCodeStatus.REVOKED]


async def test_generated_codes_are_stored_hashed(world: World) -> None:
    paid = await world.add("Paid", PRICE)
    codes = await world.codes(paid, 3)
    stored = list(world.db.state.access_codes.values())
    assert [c.digest for c in stored] == [world.vault.digest(c) for c in codes]
    assert all(c.status is AccessCodeStatus.ISSUED for c in stored)


@pytest.mark.parametrize("count", [0, 51])
async def test_code_batch_size_is_bounded(world: World, count: int) -> None:
    paid = await world.add("Paid", PRICE)
    with pytest.raises(ValidationError):
        await world.codes(paid, count)


async def test_free_movies_get_no_codes(world: World) -> None:
    free = await world.add("Free")
    with pytest.raises(MovieIsFreeError):
        await world.codes(free)


async def test_price_changes(world: World) -> None:
    movie = await world.add("Film")
    assert movie.id is not None
    updated = await SetMoviePrice(world.uow())(BOT, movie.id, PRICE)
    assert updated.price == PRICE
    with pytest.raises(ValidationError):
        await SetMoviePrice(world.uow())(BOT, movie.id, Money.from_uzs(5))
    assert (await SetMoviePrice(world.uow())(BOT, movie.id, None)).is_free


async def test_listing_pages_newest_first(world: World) -> None:
    for i in range(23):
        await world.add(f"M{i}")
    listing = ListMovies(world.uow())
    first = await listing(BOT, 0)
    assert (first.page, first.pages, first.movies[0].title) == (0, 3, "M22")
    last = await ListMovies(world.uow())(BOT, 99)  # clamped
    assert (last.page, [m.title for m in last.movies]) == (2, ["M2", "M1", "M0"])
    empty = await ListMovies(world.uow())(OTHER_BOT)
    assert (empty.pages, list(empty.movies)) == (1, [])


async def test_stats(world: World) -> None:
    paid = await world.add("Paid", PRICE)
    await world.add("Free")
    [code] = await world.codes(paid)
    await world.redeem(7, code)
    stats = await GetMovieStats(world.uow())(BOT)
    assert (stats.movies, stats.redeemed, stats.paid, stats.revenue) == (2, 1, 0, Money.zero())
