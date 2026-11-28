from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.payments.webhook_urls import (
    MoviePurchaseWebhookUrls,
    WebhookTokenSigner,
)
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.application.tenants.members import JoinBot, JoinCommand
from ebuilder.application.tenants.movie_purchases import (
    ConfirmationOutcome,
    ConfirmMoviePurchase,
    PurchaseConfirmation,
    PurchaseInvoice,
    StartMoviePurchase,
    StartPurchaseCommand,
)
from ebuilder.application.tenants.movies import AddMovie, AddMovieCommand, RedeemAccessCode
from ebuilder.application.tenants.payment_accounts import GetPaymentAccount, SetCheckoutKey
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.errors import ValidationError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import (
    AccessCodeStatus,
    CodeSource,
    MediaKind,
    Movie,
    MovieAlreadyOwnedError,
    MovieId,
    MovieIsFreeError,
    MovieNotFoundError,
    MoviePurchase,
    PaymentsNotConfiguredError,
    PaymentsUnavailableError,
    PurchaseId,
    PurchaseStatus,
)
from ebuilder.domain.users.entities import UserId
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeCheckoutGateway, FakeClock, FakeDatabase, FakeUnitOfWork
from tests.fakes_movies import FakeMerchants, FakeVault

BOT = BotId(uuid4())
PRICE = Money.from_uzs(15_000)
BUYER = 7
TOKEN = "555000:" + "X" * 35
OWNER_KEY = "owner-shop-key"
TTL = timedelta(hours=1)
URLS = MoviePurchaseWebhookUrls(
    "https://ebuilder.uz", WebhookTokenSigner(b"m" * 32, purpose="movie")
)


class World:
    def __init__(self) -> None:
        self.db = FakeDatabase()
        self.clock = FakeClock()
        self.cipher = AesGcmTokenCipher(b"c" * 32)
        self.vault = FakeVault()
        self.merchants = FakeMerchants()
        owner = self.db.add_user(1000)
        assert owner.id is not None
        self.db.state.bots[BOT] = Bot(
            id=BOT,
            owner_id=UserId(owner.id),
            telegram_bot_id=555000,
            username="kino_bot",
            template_code="kino",
            token_ciphertext=self.cipher.encrypt(TOKEN),
            token_fingerprint="f" * 16,
            webhook_id="w" * 24,
            status=BotStatus.ACTIVE,
            paid_until=self.clock.now() + timedelta(days=30),
        )

    @property
    def shop(self) -> FakeCheckoutGateway:
        return self.merchants.shop(OWNER_KEY)

    def uow(self) -> FakeUnitOfWork:
        return FakeUnitOfWork(self.db)

    async def setup(self, price: Money | None = PRICE, *, connect: bool = True) -> Movie:
        await JoinBot(self.uow(), self.clock)(JoinCommand(BOT, BUYER, "Buyer", None, "ru"))
        if connect:
            await SetCheckoutKey(self.uow(), self.cipher, self.clock)(BOT, OWNER_KEY)
        return await AddMovie(self.uow(), self.clock)(
            AddMovieCommand(BOT, "Avatar", "file", MediaKind.VIDEO, price)
        )

    async def start(self, movie_id: MovieId | None, buyer: int = BUYER) -> PurchaseInvoice:
        assert movie_id is not None
        use_case = StartMoviePurchase(
            self.uow(), self.clock, self.cipher, self.merchants, URLS, TTL
        )
        return await use_case(StartPurchaseCommand(BOT, buyer, movie_id, "kino_bot"))

    async def confirm(
        self, purchase_id: PurchaseId, requester: int | None = None
    ) -> PurchaseConfirmation:
        use_case = ConfirmMoviePurchase(
            self.uow(), self.clock, self.cipher, self.merchants, self.vault
        )
        return await use_case(purchase_id, requester=requester)

    def pay(self, purchase_id: PurchaseId, amount: Money | None = None) -> None:
        purchase = self.db.state.purchases[purchase_id]
        assert purchase.external_id is not None
        self.shop.set_status(purchase.external_id, ProviderPaymentStatus.PAID, amount)


@pytest.fixture
def world() -> World:
    return World()


async def test_key_is_encrypted_and_fingerprinted(world: World) -> None:
    account = await SetCheckoutKey(world.uow(), world.cipher, world.clock)(BOT, f"  {OWNER_KEY} ")
    assert account is not None
    assert OWNER_KEY.encode() not in account.api_key_ciphertext
    assert world.cipher.decrypt(account.api_key_ciphertext) == OWNER_KEY
    assert account.key_fingerprint == world.cipher.fingerprint(OWNER_KEY)
    assert await GetPaymentAccount(world.uow())(BOT) is not None
    assert await SetCheckoutKey(world.uow(), world.cipher, world.clock)(BOT, None) is None
    assert await GetPaymentAccount(world.uow())(BOT) is None


@pytest.mark.parametrize("bad", ["", "short", "has space in it", "x" * 257])
async def test_malformed_keys_are_rejected(world: World, bad: str) -> None:
    with pytest.raises(ValidationError):
        await SetCheckoutKey(world.uow(), world.cipher, world.clock)(BOT, bad)


async def test_invoice_is_created_in_the_owners_shop(world: World) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    assert invoice.amount == PRICE  # from the movie, never from the client
    purchase = world.db.state.purchases[invoice.purchase_id]
    assert (purchase.status, purchase.pay_url) == (PurchaseStatus.PENDING, invoice.pay_url)
    assert purchase.expires_at == world.clock.now() + TTL
    assert world.merchants.shops.keys() == {OWNER_KEY}
    assert world.merchants.return_urls == ["https://t.me/kino_bot"]
    assert world.shop.last_webhook_url == URLS.for_purchase(invoice.purchase_id)


async def test_open_invoice_is_reused(world: World) -> None:
    movie = await world.setup()
    first = await world.start(movie.id)
    again = await world.start(movie.id)
    assert again.purchase_id == first.purchase_id
    assert len(world.db.state.purchases) == 1


async def test_expired_invoice_is_replaced_after_the_grace_period(world: World) -> None:
    movie = await world.setup()
    first = await world.start(movie.id)
    world.clock.current += TTL + timedelta(minutes=1)
    with pytest.raises(PaymentsUnavailableError):  # may still be settling
        await world.start(movie.id)
    world.clock.current += timedelta(minutes=5)
    second = await world.start(movie.id)
    assert second.purchase_id != first.purchase_id
    assert world.db.state.purchases[first.purchase_id].status is PurchaseStatus.EXPIRED


async def test_gateway_failure_fails_the_purchase(world: World) -> None:
    movie = await world.setup()
    world.shop.fail_create = True
    with pytest.raises(PaymentsUnavailableError):
        await world.start(movie.id)
    [purchase] = world.db.state.purchases.values()
    assert purchase.status is PurchaseStatus.FAILED
    world.shop.fail_create = False
    assert (await world.start(movie.id)).pay_url  # a retry starts fresh


async def test_cannot_buy_without_a_shop(world: World) -> None:
    movie = await world.setup(connect=False)
    with pytest.raises(PaymentsNotConfiguredError):
        await world.start(movie.id)


async def test_cannot_buy_free_unknown_or_owned_movies(world: World) -> None:
    free = await world.setup(price=None)
    with pytest.raises(MovieIsFreeError) as caught:
        await world.start(free.id)
    assert caught.value.movie == free
    with pytest.raises(MovieNotFoundError):
        await world.start(MovieId(404))

    paid = await AddMovie(world.uow(), world.clock)(
        AddMovieCommand(BOT, "Paid", "file", MediaKind.VIDEO, PRICE)
    )
    invoice = await world.start(paid.id)
    world.pay(invoice.purchase_id)
    result = await world.confirm(invoice.purchase_id)
    assert result.code is not None
    await RedeemAccessCode(world.uow(), world.vault, world.clock)(BOT, BUYER, result.code)
    with pytest.raises(MovieAlreadyOwnedError):
        await world.start(paid.id)


async def test_payment_issues_exactly_one_code(world: World) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    assert (await world.confirm(invoice.purchase_id)).outcome is ConfirmationOutcome.STILL_PENDING
    world.pay(invoice.purchase_id)

    first = await world.confirm(invoice.purchase_id)
    assert first.outcome is ConfirmationOutcome.PAID_NOW
    assert (first.title, first.buyer_language, first.bot_token) == ("Avatar", "ru", TOKEN)
    [code] = world.db.state.access_codes.values()
    assert (code.source, code.issued_to, code.status) == (
        CodeSource.PURCHASE,
        BUYER,
        AccessCodeStatus.ISSUED,
    )
    purchase = world.db.state.purchases[invoice.purchase_id]
    assert (purchase.status, purchase.access_code_id) == (PurchaseStatus.PAID, code.id)

    again = await world.confirm(invoice.purchase_id, requester=BUYER)
    assert again.outcome is ConfirmationOutcome.ALREADY_PAID
    assert again.code == first.code  # shown again, not re-issued
    assert again.bot_token is None  # nothing to notify
    assert len(world.db.state.access_codes) == 1


async def test_only_the_buyer_can_check(world: World) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    world.pay(invoice.purchase_id)
    result = await world.confirm(invoice.purchase_id, requester=8)
    assert result.outcome is ConfirmationOutcome.UNKNOWN
    assert result.code is None
    assert world.db.state.access_codes == {}
    assert (await world.confirm(PurchaseId(uuid4()))).outcome is ConfirmationOutcome.UNKNOWN


async def test_amount_mismatch_is_rejected(world: World) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    world.pay(invoice.purchase_id, amount=Money.from_uzs(1_000))
    result = await world.confirm(invoice.purchase_id)
    assert result.outcome is ConfirmationOutcome.REJECTED
    assert world.db.state.purchases[invoice.purchase_id].status is PurchaseStatus.PENDING
    assert world.db.state.access_codes == {}


@pytest.mark.parametrize("status", [ProviderPaymentStatus.CANCELED, ProviderPaymentStatus.REVERSED])
async def test_canceled_payment_fails_the_purchase(
    world: World, status: ProviderPaymentStatus
) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    purchase = world.db.state.purchases[invoice.purchase_id]
    assert purchase.external_id is not None
    world.shop.set_status(purchase.external_id, status)
    assert (await world.confirm(invoice.purchase_id)).outcome is ConfirmationOutcome.CANCELED
    assert world.db.state.purchases[invoice.purchase_id].status is PurchaseStatus.FAILED
    assert (await world.confirm(invoice.purchase_id)).outcome is ConfirmationOutcome.CANCELED


async def test_checkout_down_or_disconnected_is_retryable(world: World) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    world.shop.fail_status = True
    with pytest.raises(PaymentsUnavailableError):
        await world.confirm(invoice.purchase_id)
    world.shop.fail_status = False
    await SetCheckoutKey(world.uow(), world.cipher, world.clock)(BOT, None)
    with pytest.raises(PaymentsUnavailableError):
        await world.confirm(invoice.purchase_id)
    assert world.db.state.purchases[invoice.purchase_id].status is PurchaseStatus.PENDING


async def test_payment_after_expiry_still_counts(world: World) -> None:
    movie = await world.setup()
    invoice = await world.start(movie.id)
    world.clock.current += TTL + timedelta(minutes=2)
    world.pay(invoice.purchase_id)
    assert (await world.confirm(invoice.purchase_id)).outcome is ConfirmationOutcome.PAID_NOW


async def test_tap_during_invoice_creation_waits_for_it(world: World) -> None:
    """A second "Buy" while the first is still talking to Checkout must not close it."""
    movie = await world.setup()
    assert movie.id is not None
    in_flight = MoviePurchase(
        id=PurchaseId(uuid4()),
        bot_id=BOT,
        movie_id=movie.id,
        buyer_telegram_id=BUYER,
        amount=PRICE,
        expires_at=world.clock.now() + TTL,
        created_at=world.clock.now(),
    )
    world.db.state.purchases[in_flight.id] = in_flight
    with pytest.raises(PaymentsUnavailableError):
        await world.start(movie.id)
    assert world.db.state.purchases[in_flight.id].status is PurchaseStatus.PENDING

    world.clock.current += timedelta(minutes=3)  # that attempt evidently crashed
    invoice = await world.start(movie.id)
    assert invoice.purchase_id != in_flight.id
    assert world.db.state.purchases[in_flight.id].status is PurchaseStatus.FAILED
