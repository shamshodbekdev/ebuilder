"""Movie-code template conversations through the real tenant dispatcher and use cases."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import pytest
from aiogram.methods import (
    AnswerCallbackQuery,
    DeleteMessage,
    EditMessageText,
    SendDocument,
    SendMessage,
    SendVideo,
)
from dishka import Provider, Scope, provide

from ebuilder.application.ports.crypto import TokenCipher
from ebuilder.application.ports.movies import AccessCodeVault, CheckoutGatewayFactory
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.di import MoviesProvider
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.money import Money
from ebuilder.domain.tenants.movies import MediaKind, Movie, MovieId, PurchaseStatus
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from ebuilder.presentation.telegram.templates.kino import build_router
from ebuilder.presentation.telegram.templates.kino.callbacks import (
    BuyCb,
    CheckCb,
    MovieCb,
    PaymentsCb,
    WatchCb,
)
from ebuilder.presentation.telegram.templates.kino.texts import TEXTS
from tests.fakes_movies import FakeMerchants, FakeVault
from tests.unit.templates.conftest import OWNER_ID

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from ebuilder.application.bots.resolve_tenant import TenantBot
    from tests.fakes import FakeDatabase
    from tests.telegram_harness import Conversation

UZ, RU = TEXTS["uz"], TEXTS["ru"]
VIDEO = {
    "video": {"file_id": "vid-1", "file_unique_id": "u", "width": 1, "height": 1, "duration": 60}
}
KEY = "owner-shop-key-123"
CIPHER = AesGcmTokenCipher(b"c" * 32)


@pytest.fixture
def merchants() -> FakeMerchants:
    return FakeMerchants()


@pytest.fixture
def vault() -> FakeVault:
    return FakeVault()


@pytest.fixture
async def chat(
    open_chat: Callable[..., AsyncIterator[Conversation]],
    merchants: FakeMerchants,
    vault: FakeVault,
) -> AsyncIterator[Conversation]:
    class KinoFakes(Provider):
        @provide(scope=Scope.APP)
        def cipher(self) -> TokenCipher:
            return CIPHER

        @provide(scope=Scope.APP)
        def the_vault(self) -> AccessCodeVault:
            return vault

        @provide(scope=Scope.APP)
        def the_merchants(self) -> CheckoutGatewayFactory:
            return merchants

    async for conversation in open_chat(build_router, MoviesProvider(), KinoFakes()):
        yield conversation


@pytest.fixture
def owner(chat: Conversation) -> Conversation:
    return chat.as_user(OWNER_ID, "Owner")


def add_movie(db: FakeDatabase, tenant: TenantBot, price: Money | None = None, **kw: Any) -> Movie:
    movie_id = MovieId(len(db.state.movies) + 1)
    movie = Movie(
        id=movie_id,
        bot_id=kw.get("bot_id", tenant.bot_id),
        code=kw.get("code", movie_id),
        title=kw.get("title", "Avatar"),
        file_id=kw.get("file_id", "vid-1"),
        media_kind=kw.get("kind", MediaKind.VIDEO),
        price=price,
    )
    db.state.movies[movie_id] = movie
    return movie


def alerts(chat: Conversation) -> list[str]:
    return [a.text for a in chat.session.of(AnswerCallbackQuery) if a.text]


def buttons(message: SendMessage) -> list[Any]:
    markup = message.reply_markup
    assert markup is not None
    return [b for row in markup.inline_keyboard for b in row]  # type: ignore[union-attr]


async def connect_shop(owner: Conversation) -> None:
    await owner.press(PaymentsCb(action="set").pack())
    await owner.say(KEY)


# ---------------------------------------------------------------- viewers


async def test_start_greets_viewers_and_owner(chat: Conversation, owner: Conversation) -> None:
    await chat.say("/start")
    assert "<code>125</code>" in chat.session.last_message().text
    await owner.say("/start")
    reply = owner.session.last_message()
    assert reply.text == UZ["admin.welcome"]
    labels = [b.text for row in reply.reply_markup.keyboard for b in row]  # type: ignore[union-attr]
    assert UZ["admin.add"] in labels


async def test_free_movie_is_sent_protected(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    add_movie(db, tenant, title="Free <film>")
    await chat.say("1")
    [video] = chat.session.of(SendVideo)
    assert (video.video, video.protect_content) == ("vid-1", True)
    assert video.caption is not None
    assert "Free &lt;film&gt;" in video.caption


async def test_documents_are_sent_as_documents(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    add_movie(db, tenant, kind=MediaKind.DOCUMENT, file_id="doc-1")
    await chat.say("/start 1")  # deep link t.me/<bot>?start=1
    [document] = chat.session.of(SendDocument)
    assert (document.document, document.protect_content) == ("doc-1", True)


async def test_unknown_and_deleted_codes(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot, clock: Any
) -> None:
    movie = add_movie(db, tenant)
    movie.delete(clock.now())
    await chat.say("1")
    assert chat.session.last_message().text == UZ["movie.not_found"]
    await chat.say("999")
    assert chat.session.last_message().text == UZ["movie.not_found"]
    await chat.say("hello")
    assert chat.session.last_message().text == UZ["hint"]


async def test_another_bots_movie_is_invisible(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    add_movie(db, tenant, bot_id=BotId(uuid4()))
    await chat.say("1")
    assert chat.session.last_message().text == UZ["movie.not_found"]


async def test_paid_movie_offers_purchase(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    await chat.say("1")
    assert chat.session.of(SendVideo) == []
    reply = chat.session.last_message()
    assert "15 000 UZS" in reply.text
    [buy] = buttons(reply)
    assert buy.callback_data == BuyCb(movie_id=movie.id or 0).pack()


async def test_buying_without_a_shop_is_explained(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    await chat.say("/start")
    await chat.press(BuyCb(movie_id=movie.id or 0).pack())
    assert alerts(chat) == [UZ["purchase.not_configured"]]
    assert db.state.purchases == {}


async def test_full_purchase_flow(
    chat: Conversation,
    owner: Conversation,
    db: FakeDatabase,
    tenant: TenantBot,
    merchants: FakeMerchants,
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    await connect_shop(owner)
    await chat.say("/start")
    await chat.press(BuyCb(movie_id=movie.id or 0).pack())

    invoice = chat.session.last_message()
    pay, check = buttons(invoice)
    [purchase] = db.state.purchases.values()
    assert pay.url == purchase.pay_url
    assert check.callback_data == CheckCb(purchase=purchase.id.hex).pack()
    assert purchase.amount == Money.from_uzs(15_000)

    await chat.press(check.callback_data)
    assert alerts(chat)[-1] == UZ["purchase.pending"]

    assert purchase.external_id is not None
    merchants.shop(KEY).set_status(purchase.external_id, ProviderPaymentStatus.PAID)
    await chat.press(check.callback_data)
    code_msg = chat.session.last_message()
    assert "TEST-0000-0001" in code_msg.text
    assert db.state.purchases[purchase.id].status is PurchaseStatus.PAID

    chat.session.clear()
    [watch] = buttons(code_msg)
    assert watch.callback_data == WatchCb(code="TEST00000001").pack()
    await chat.press(watch.callback_data)
    assert len(chat.session.of(SendVideo)) == 1
    await chat.say("1")  # unlocked for good: the public code now works too
    assert len(chat.session.of(SendVideo)) == 2


async def test_someone_elses_purchase_cannot_be_checked(
    chat: Conversation,
    owner: Conversation,
    db: FakeDatabase,
    tenant: TenantBot,
    merchants: FakeMerchants,
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    await connect_shop(owner)
    await chat.press(BuyCb(movie_id=movie.id or 0).pack())
    [purchase] = db.state.purchases.values()
    assert purchase.external_id is not None
    merchants.shop(KEY).set_status(purchase.external_id, ProviderPaymentStatus.PAID)

    thief = chat.as_user(666, "Thief")
    thief.session.clear()
    await thief.press(CheckCb(purchase=purchase.id.hex).pack())
    assert all("TEST" not in t for t in thief.session.texts())
    assert db.state.access_codes == {}
    await thief.press(CheckCb(purchase="not-a-uuid").pack())  # forged garbage


async def test_codes_are_one_time(
    chat: Conversation, owner: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    await owner.press(MovieCb(action="codes", movie_id=movie.id or 0).pack())
    await owner.say("2")
    assert "TEST-0000-0001" in owner.session.last_message().text

    await chat.say("test 0000 0001")  # typed loosely
    assert len(chat.session.of(SendVideo)) == 1
    friend = chat.as_user(5555, "Friend")
    await friend.say("TEST-0000-0001")
    assert friend.session.last_message().text == UZ["code.used"]
    await friend.say("TEST-9999-9999")
    assert friend.session.last_message().text == UZ["code.invalid"]
    await friend.say("TEST-0000-0002")
    assert len(chat.session.of(SendVideo)) == 2


# ---------------------------------------------------------------- admin panel


async def test_owner_adds_a_paid_movie(owner: Conversation, db: FakeDatabase) -> None:
    await owner.say(UZ["admin.add"])
    await owner.say("not a video")
    assert owner.session.last_message().text == UZ["add.media_wrong"]
    await owner.send(VIDEO)
    await owner.say("  ")
    assert owner.session.last_message().text == UZ["add.title_wrong"]
    await owner.say("Avatar 2")
    await owner.say("500")
    assert "1 000 UZS" in owner.session.last_message().text  # explains the bounds
    await owner.say("15 000")
    assert "<code>1</code>" in owner.session.last_message().text
    [movie] = db.state.movies.values()
    assert (movie.title, movie.file_id, movie.media_kind, movie.price) == (
        "Avatar 2",
        "vid-1",
        MediaKind.VIDEO,
        Money.from_uzs(15_000),
    )


async def test_owner_adds_a_free_document(owner: Conversation, db: FakeDatabase) -> None:
    await owner.say(UZ["admin.add"])
    await owner.send({"document": {"file_id": "doc-9", "file_unique_id": "u"}})
    await owner.say("Kino")
    await owner.say(UZ["admin.free"])
    [movie] = db.state.movies.values()
    assert (movie.media_kind, movie.price) == (MediaKind.DOCUMENT, None)


async def test_menu_buttons_leave_a_form(owner: Conversation, db: FakeDatabase) -> None:
    await owner.say(UZ["admin.add"])
    await owner.send(VIDEO)
    await owner.say(UZ["admin.list"])  # instead of a title
    assert owner.session.last_message().text == UZ["list.empty"]
    await owner.say("Title?")
    assert db.state.movies == {}
    await owner.say(UZ["admin.add"])
    await owner.say(UZ["admin.cancel"])
    assert owner.session.last_message().text == UZ["admin.cancelled"]


async def test_owner_catalog_card_and_actions(
    owner: Conversation, chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    for i in range(11):
        add_movie(db, tenant, title=f"M{i}")
    await owner.say(UZ["admin.list"])
    listing = owner.session.last_message()
    assert "(1/2)" in listing.text
    assert buttons(listing)[-1].text == "▶️"

    mid = movie.id or 0
    await owner.press(MovieCb(action="open", movie_id=mid).pack())
    card = owner.session.of(EditMessageText)[-1]
    assert "0 faol" in card.text

    await owner.press(MovieCb(action="codes", movie_id=mid).pack())
    await owner.say("99")
    assert "50" in owner.session.last_message().text
    await owner.say("3")
    await owner.press(MovieCb(action="revoke", movie_id=mid).pack())
    assert alerts(owner)[-1] == UZ["codes.revoked"].format(count=3)

    await owner.press(MovieCb(action="price", movie_id=mid).pack())
    await owner.say(UZ["admin.free"])
    assert db.state.movies[mid].is_free
    await chat.say("1")
    assert len(chat.session.of(SendVideo)) == 1

    await owner.press(MovieCb(action="delete", movie_id=mid).pack())
    assert "<code>1</code>" in owner.session.of(EditMessageText)[-1].text
    await owner.press(MovieCb(action="delete_yes", movie_id=mid).pack())
    assert not db.state.movies[mid].is_available
    await chat.say("1")
    assert chat.session.last_message().text == UZ["movie.not_found"]


async def test_free_movie_has_no_codes(
    owner: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    movie = add_movie(db, tenant)
    await owner.press(MovieCb(action="codes", movie_id=movie.id or 0).pack())
    assert alerts(owner) == [UZ["card.free_no_codes"]]


async def test_owner_connects_and_disconnects_the_shop(
    owner: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    await owner.say(UZ["admin.payments"])
    assert owner.session.last_message().text == UZ["payments.status_off"]
    await owner.press(PaymentsCb(action="set").pack())
    await owner.say("bad key with spaces")
    assert owner.session.last_message().text == UZ["payments.bad_key"]
    key_message = await owner.say(KEY)
    assert key_message in [d.message_id for d in owner.session.of(DeleteMessage)]
    account = db.state.payment_accounts[tenant.bot_id]
    assert CIPHER.decrypt(account.api_key_ciphertext) == KEY
    assert KEY not in "".join(owner.session.texts())  # never echoed back

    await owner.say(UZ["admin.payments"])
    assert account.key_fingerprint[-6:] in owner.session.last_message().text
    await owner.press(PaymentsCb(action="remove").pack())
    assert tenant.bot_id not in db.state.payment_accounts


async def test_stats(owner: Conversation, db: FakeDatabase, tenant: TenantBot) -> None:
    add_movie(db, tenant)
    await owner.say("/start")
    await owner.say(UZ["admin.stats"])
    text = owner.session.last_message().text
    assert "Kinolar: <b>1</b>" in text
    assert "Tushum: <b>0 UZS</b>" in text


async def test_viewers_cannot_use_the_admin_panel(
    chat: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    movie = add_movie(db, tenant, Money.from_uzs(15_000))
    await chat.say("/start")
    chat.session.clear()
    for forged in (
        MovieCb(action="delete_yes", movie_id=movie.id or 0).pack(),
        MovieCb(action="codes", movie_id=movie.id or 0).pack(),
        PaymentsCb(action="remove").pack(),
    ):
        await chat.press(forged)
    await chat.say(UZ["admin.add"])
    assert movie.is_available and db.state.access_codes == {}
    assert chat.session.of(EditMessageText) == []
    assert chat.session.last_message().text == UZ["hint"]


async def test_owner_cannot_touch_another_bots_movie(
    owner: Conversation, db: FakeDatabase, tenant: TenantBot
) -> None:
    foreign = add_movie(db, tenant, Money.from_uzs(15_000), bot_id=BotId(uuid4()))
    await owner.press(MovieCb(action="delete_yes", movie_id=foreign.id or 0).pack())
    assert alerts(owner) == [UZ["gone"]]
    assert foreign.is_available


async def test_russian_viewer(chat: Conversation, db: FakeDatabase, tenant: TenantBot) -> None:
    chat.language_code = "ru"
    add_movie(db, tenant, Money.from_uzs(15_000))
    await chat.say("1")
    assert "Купить" in buttons(chat.session.last_message())[0].text
