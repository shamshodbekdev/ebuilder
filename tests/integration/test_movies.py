"""Movie-code persistence and its races against real PostgreSQL."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from ebuilder.application.payments.webhook_urls import (
    MoviePurchaseWebhookUrls,
    WebhookTokenSigner,
)
from ebuilder.application.ports.movies import (
    DuplicateMovieCodeError,
    DuplicatePendingPurchaseError,
)
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.application.tenants.members import JoinBot, JoinCommand
from ebuilder.application.tenants.movie_purchases import (
    ConfirmationOutcome,
    ConfirmMoviePurchase,
    PurchaseConfirmation,
    StartMoviePurchase,
    StartPurchaseCommand,
)
from ebuilder.application.tenants.movies import (
    AddMovie,
    AddMovieCommand,
    GenerateAccessCodes,
    RedeemAccessCode,
)
from ebuilder.application.tenants.payment_accounts import SetCheckoutKey
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    AccessCodeId,
    AccessCodeUsedError,
    CodeSource,
    MediaKind,
    Movie,
    MovieId,
    MoviePurchase,
    PaymentAccount,
    PaymentsUnavailableError,
    PurchaseId,
    PurchaseStatus,
)
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.repositories.movies import SqlAccessCodeRepository
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from ebuilder.infrastructure.security.access_codes import HmacAccessCodeVault
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes_movies import FakeMerchants

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 1, tzinfo=UTC)
PRICE = Money.from_uzs(15_000)
CIPHER = AesGcmTokenCipher(b"c" * 32)
VAULT = HmacAccessCodeVault(b"k" * 32, CIPHER)
URLS = MoviePurchaseWebhookUrls(
    "https://ebuilder.uz", WebhookTokenSigner(b"m" * 32, purpose="movie")
)
TOKEN = "555000:" + "X" * 35


@pytest.fixture
async def bot_id(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> BotId:
    owner = await make_user()
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=920001,
        username="kino_test_bot",
        template_code="kino",
        token_ciphertext=CIPHER.encrypt(TOKEN),
        token_fingerprint="k" * 16,
        webhook_id=uuid4().hex,
        status=BotStatus.ACTIVE,
        paid_until=T0 + timedelta(days=30),
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.bots.add(bot)
        await uow.commit()
    return bot.id


def uow(factory: async_sessionmaker[AsyncSession]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(factory)


async def add_movie(
    factory: async_sessionmaker[AsyncSession], bot_id: BotId, price: Money | None = PRICE
) -> Movie:
    return await AddMovie(uow(factory), SystemClock())(
        AddMovieCommand(bot_id, "Avatar", "file-1", MediaKind.VIDEO, price)
    )


async def test_movie_round_trip_and_code_allocation(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    first = await add_movie(session_factory, bot_id)
    second = await add_movie(session_factory, bot_id, price=None)
    assert (first.code, second.code, second.price) == (1, 2, None)
    async with uow(session_factory) as u:
        assert await u.movies.by_code(bot_id, 1) == first
        assert await u.movies.get(BotId(uuid4()), MovieId(first.id or 0)) is None  # scoped
        assert second.id is not None
        stored = await u.movies.get(bot_id, second.id)
        assert stored is not None
        stored.delete(T0)
        await u.movies.save(stored)
        await u.commit()
    async with uow(session_factory) as u:
        assert await u.movies.next_code(bot_id) == 3  # deleted codes stay taken
        assert await u.movies.count_available(bot_id) == 1
        assert [m.code for m in await u.movies.list_available(bot_id, offset=0, limit=10)] == [1]
        with pytest.raises(DuplicateMovieCodeError):
            await u.movies.add(
                Movie(bot_id=bot_id, code=1, title="X", file_id="f", media_kind=MediaKind.VIDEO)
            )


async def test_concurrent_adds_get_distinct_codes(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    movies = await asyncio.gather(*(add_movie(session_factory, bot_id) for _ in range(3)))
    assert sorted(m.code for m in movies) == [1, 2, 3]


async def test_access_code_queries(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    movie = await add_movie(session_factory, bot_id)
    assert movie.id is not None
    codes = await GenerateAccessCodes(uow(session_factory), VAULT)(bot_id, movie.id, 3)
    await RedeemAccessCode(uow(session_factory), VAULT, SystemClock())(bot_id, 7, codes[0])
    async with uow(session_factory) as u:
        assert await u.access_codes.has_redeemed(bot_id, movie.id, 7)
        assert not await u.access_codes.has_redeemed(bot_id, movie.id, 8)
        assert await u.access_codes.revoke_unused(bot_id, movie.id) == 2
        await u.commit()
    async with uow(session_factory) as u:
        counts = await u.access_codes.counts(bot_id, movie.id)
        assert (counts.issued, counts.redeemed, counts.revoked) == (0, 1, 2)
        assert await u.access_codes.redeemed_count(bot_id) == 1
        stored = await u.access_codes.by_digest(bot_id, VAULT.digest(codes[1]))
        assert stored is not None
        assert VAULT.reveal(stored.ciphertext) == codes[1]
    # The same digest cannot exist twice in one bot.
    async with uow(session_factory) as u:
        with pytest.raises(IntegrityError, match="uq_movie_access_codes_bot_digest"):
            await u.access_codes.add_many([stored])


async def test_concurrent_redemptions_of_one_code_have_one_winner(
    session_factory: async_sessionmaker[AsyncSession],
    bot_id: BotId,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    movie = await add_movie(session_factory, bot_id)
    assert movie.id is not None
    [code] = await GenerateAccessCodes(uow(session_factory), VAULT)(bot_id, movie.id, 1)

    # Hold every redeemer right after it read the code, so without the row lock they would all
    # see it unused at once. With the lock, later readers block in the database instead and
    # the barrier just times out.
    users = range(100, 105)
    barrier = asyncio.Barrier(len(users))
    original = SqlAccessCodeRepository.by_digest

    async def held(self: SqlAccessCodeRepository, *args: Any, **kwargs: Any) -> Any:
        found = await original(self, *args, **kwargs)
        with contextlib.suppress(TimeoutError, asyncio.BrokenBarrierError):
            await asyncio.wait_for(barrier.wait(), timeout=0.3)
        return found

    monkeypatch.setattr(SqlAccessCodeRepository, "by_digest", held)

    async def attempt(user: int) -> bool:
        try:
            await RedeemAccessCode(uow(session_factory), VAULT, SystemClock())(bot_id, user, code)
        except AccessCodeUsedError:
            return False
        return True

    results = await asyncio.gather(*(attempt(user) for user in users))
    assert sum(results) == 1


async def test_purchase_constraints(
    session_factory: async_sessionmaker[AsyncSession], engine: AsyncEngine, bot_id: BotId
) -> None:
    movie = await add_movie(session_factory, bot_id)
    movie_id = movie.id
    assert movie_id is not None

    def purchase() -> MoviePurchase:
        return MoviePurchase(
            id=PurchaseId(uuid4()),
            bot_id=bot_id,
            movie_id=movie_id,
            buyer_telegram_id=7,
            amount=PRICE,
            expires_at=T0,
            created_at=T0,
        )

    first = purchase()
    async with uow(session_factory) as u:
        await u.movie_purchases.add(first)
        with pytest.raises(DuplicatePendingPurchaseError):
            await u.movie_purchases.add(purchase())  # one open purchase per buyer and movie
        first.mark_failed()
        await u.movie_purchases.save(first)
        await u.movie_purchases.add(purchase())  # allowed once the first is closed
        await u.commit()
    async with engine.begin() as conn:
        with pytest.raises(DBAPIError, match="ck_movie_purchases_paid_iff_code"):
            await conn.execute(
                text("UPDATE movie_purchases SET status = 'paid', paid_at = now() WHERE id = :i"),
                {"i": first.id},
            )


async def test_payment_account_upsert_and_delete(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    for key in ("first-key-1", "second-key-2"):
        async with uow(session_factory) as u:
            await u.payment_accounts.put(
                PaymentAccount(
                    bot_id=bot_id,
                    api_key_ciphertext=CIPHER.encrypt(key),
                    key_fingerprint=CIPHER.fingerprint(key),
                )
            )
            await u.commit()
    async with uow(session_factory) as u:
        account = await u.payment_accounts.get(bot_id)
        assert account is not None
        assert CIPHER.decrypt(account.api_key_ciphertext) == "second-key-2"
        assert await u.payment_accounts.delete(bot_id)
        assert not await u.payment_accounts.delete(bot_id)
        await u.commit()


async def _paid_purchase(
    factory: async_sessionmaker[AsyncSession], bot_id: BotId, merchants: FakeMerchants
) -> PurchaseId:
    await JoinBot(uow(factory), SystemClock())(JoinCommand(bot_id, 7, "Buyer", None, "uz"))
    await SetCheckoutKey(uow(factory), CIPHER, SystemClock())(bot_id, "owner-key-1")
    movie = await add_movie(factory, bot_id)
    assert movie.id is not None
    start = StartMoviePurchase(
        uow(factory), SystemClock(), CIPHER, merchants, URLS, timedelta(hours=1)
    )
    invoice = await start(StartPurchaseCommand(bot_id, 7, movie.id, "kino_test_bot"))
    async with uow(factory) as u:
        purchase = await u.movie_purchases.get(invoice.purchase_id)
    assert purchase is not None and purchase.external_id is not None
    merchants.shop("owner-key-1").set_status(purchase.external_id, ProviderPaymentStatus.PAID)
    return invoice.purchase_id


async def test_concurrent_confirmations_issue_one_code(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    merchants = FakeMerchants()
    purchase_id = await _paid_purchase(session_factory, bot_id, merchants)

    def confirm() -> Awaitable[PurchaseConfirmation]:
        return ConfirmMoviePurchase(uow(session_factory), SystemClock(), CIPHER, merchants, VAULT)(
            purchase_id
        )

    results = await asyncio.gather(*(confirm() for _ in range(8)))
    outcomes = [r.outcome for r in results]
    assert outcomes.count(ConfirmationOutcome.PAID_NOW) == 1
    assert outcomes.count(ConfirmationOutcome.ALREADY_PAID) == 7
    assert len({r.code for r in results}) == 1
    winner = next(r for r in results if r.outcome is ConfirmationOutcome.PAID_NOW)
    assert winner.bot_token == TOKEN
    async with uow(session_factory) as u:
        purchase = await u.movie_purchases.get(purchase_id)
        assert purchase is not None and purchase.status is PurchaseStatus.PAID
        code = await u.access_codes.get(AccessCodeId(purchase.access_code_id or 0))
        assert code is not None and code.source is CodeSource.PURCHASE
        sales = await u.movie_purchases.sales(bot_id)
        assert (sales.paid, sales.revenue) == (1, PRICE)


async def test_double_tap_on_buy_creates_one_purchase(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    await SetCheckoutKey(uow(session_factory), CIPHER, SystemClock())(bot_id, "owner-key-1")
    movie = await add_movie(session_factory, bot_id)
    movie_id = movie.id
    assert movie_id is not None
    merchants = FakeMerchants()

    async def tap() -> str | None:
        start = StartMoviePurchase(
            uow(session_factory), SystemClock(), CIPHER, merchants, URLS, timedelta(hours=1)
        )
        try:
            invoice = await start(StartPurchaseCommand(bot_id, 7, movie_id, "kino_test_bot"))
        except PaymentsUnavailableError:
            return None
        return invoice.pay_url

    urls = [u for u in await asyncio.gather(*(tap() for _ in range(5))) if u]
    assert urls and len(set(urls)) == 1
    async with session_factory() as session:
        pending = await session.scalar(
            text("SELECT count(*) FROM movie_purchases WHERE status = 'pending'")
        )
    assert pending == 1


async def test_codes_survive_only_in_hashed_and_encrypted_form(
    session_factory: async_sessionmaker[AsyncSession], engine: AsyncEngine, bot_id: BotId
) -> None:
    movie = await add_movie(session_factory, bot_id)
    assert movie.id is not None
    [code] = await GenerateAccessCodes(uow(session_factory), VAULT)(bot_id, movie.id, 1)
    async with engine.connect() as conn:
        dump = await conn.scalar(text("SELECT row_to_json(c)::text FROM movie_access_codes c"))
    assert dump is not None
    assert code not in dump
