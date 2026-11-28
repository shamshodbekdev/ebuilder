"""Platform bot conversations, end to end through the real dispatcher and use cases."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

import pytest
from aiogram import Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import DeleteMessage, EditMessageText, SendMessage
from dishka import Provider, Scope, provide
from pydantic import SecretStr

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.application.payments.create_checkout_deposit import CreateCheckoutDeposit
from ebuilder.application.payments.create_humo_deposit import (
    CreateHumoDeposit,
    HumoTransferTarget,
)
from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.application.ports.clock import Clock
from ebuilder.application.ports.crypto import TokenCipher
from ebuilder.application.ports.telegram import TelegramBotApi
from ebuilder.application.ports.uow import UnitOfWork
from ebuilder.config import CheckoutSettings, HumoSettings, Settings
from ebuilder.di import BotsProvider, UsersProvider, build_container
from ebuilder.domain.billing.entities import EntryKind, LedgerEntry
from ebuilder.domain.bots.entities import BotStatus
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import TelegramUserId
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from ebuilder.presentation.telegram.platform.callbacks import (
    LanguageCb,
    PlanCb,
    RenewCb,
    RenewPlanCb,
    TemplateCb,
    TopupCb,
)
from ebuilder.presentation.telegram.platform.router import build_platform_router
from ebuilder.presentation.telegram.platform.texts import t
from ebuilder.presentation.telegram.setup import attach_container
from tests.fakes import (
    FakeCheckoutGateway,
    FakeClock,
    FakeDatabase,
    FakeTelegramApi,
    FakeUnitOfWork,
)
from tests.telegram_harness import Conversation, recording_bot

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

TOKEN = "777000999:" + "E" * 35
PRICE = DEFAULT_CATALOG.template("feedback").price(DEFAULT_CATALOG.plan("1m"))


class World:
    def __init__(self) -> None:
        self.db = FakeDatabase()
        self.clock = FakeClock()
        self.telegram = FakeTelegramApi()
        self.telegram.register(TOKEN, 777000999, "my_feedback_bot")
        self.gateway = FakeCheckoutGateway()

    def fund(self, telegram_id: int, amount: Money) -> None:
        user = next(u for u in self.db.state.users.values() if u.telegram_id == telegram_id)
        assert user.id
        self.db.state.balances[user.id] += amount.tiyin
        self.db.state.entries.append(
            LedgerEntry.credit(
                user_id=user.id, amount=amount, kind=EntryKind.REFERRAL_BONUS, key="referral:t"
            )
        )


@pytest.fixture
def world() -> World:
    return World()


@pytest.fixture
async def chat(settings: Settings, world: World) -> AsyncIterator[Conversation]:
    configured = settings.model_copy(
        update={
            "checkout": CheckoutSettings(
                api_key=SecretStr("k"), webhook_secret=SecretStr("w" * 32)
            ),
            "humo": HumoSettings(
                api_id=1,
                api_hash=SecretStr("h"),
                card_number="9860123412341234",
                card_holder="ESHMATOV TOSHMAT",
            ),
        }
    )

    class Fakes(Provider):
        @provide(scope=Scope.REQUEST)
        def uow(self) -> UnitOfWork:
            return FakeUnitOfWork(world.db)

        @provide(scope=Scope.APP)
        def clock(self) -> Clock:
            return world.clock

        @provide(scope=Scope.APP)
        def telegram(self) -> TelegramBotApi:
            return world.telegram

        @provide(scope=Scope.APP)
        def cipher(self) -> TokenCipher:
            return AesGcmTokenCipher(b"c" * 32)

        @provide(scope=Scope.APP)
        def webhooks(self) -> BotWebhooks:
            return BotWebhooks("https://ebuilder.uz", b"w" * 32)

        @provide(scope=Scope.REQUEST)
        def checkout(self, uow: UnitOfWork, clock: Clock) -> CreateCheckoutDeposit:
            urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
            return CreateCheckoutDeposit(uow, world.gateway, urls, clock, timedelta(hours=1))

        @provide(scope=Scope.REQUEST)
        def humo(self, uow: UnitOfWork, clock: Clock) -> CreateHumoDeposit:
            target = HumoTransferTarget("9860123412341234", "ESHMATOV TOSHMAT")
            return CreateHumoDeposit(
                uow, clock, target, ttl=timedelta(minutes=15), late_payment_grace=timedelta(0)
            )

    container = build_container(configured, Fakes(), UsersProvider(), BotsProvider())
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(build_platform_router())
    attach_container(dispatcher, container)  # the production wiring
    yield Conversation(dispatcher, recording_bot())
    await container.close()


async def test_start_registers_user_in_their_language(chat: Conversation, world: World) -> None:
    chat.language_code = "ru"
    await chat.say("/start")
    [user] = world.db.state.users.values()
    assert (user.telegram_id, user.language) == (4242, "ru")
    reply = chat.session.last_message()
    assert "eBuilder" in reply.text
    assert reply.reply_markup is not None  # main menu


async def test_names_are_html_escaped(chat: Conversation) -> None:
    chat.first_name = "<b>Hacker</b>"
    await chat.say("/start")
    assert "&lt;b&gt;Hacker&lt;/b&gt;" in chat.session.last_message().text


async def test_balance_shows_amount_and_history(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.say(t("uz", "menu.balance"))
    assert "0 UZS" in chat.session.last_message().text
    world.fund(4242, Money.from_uzs(25_000))
    await chat.say(t("uz", "menu.balance"))
    text = chat.session.last_message().text
    assert "25 000 UZS" in text
    assert "+25 000 UZS" in text


async def test_create_bot_happy_path(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    world.fund(4242, PRICE)

    await chat.say(t("uz", "menu.create_bot"))
    await chat.press(TemplateCb(code="feedback").pack())
    await chat.press(PlanCb(template="feedback", plan="1m").pack())
    assert "@BotFather" in chat.session.last_message().text

    chat.session.clear()
    token_message_id = await chat.say(TOKEN)

    # The token message is deleted from the chat before anything else.
    [delete] = chat.session.of(DeleteMessage)
    assert delete.message_id == token_message_id
    final = chat.session.of(EditMessageText)[-1]
    assert "@my_feedback_bot" in final.text
    [bot] = world.db.state.bots.values()
    assert (bot.status, bot.template_code) == (BotStatus.ACTIVE, "feedback")
    assert world.db.balance(bot.owner_id) == 0


async def test_wrong_token_can_be_resent(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    world.fund(4242, PRICE)
    await chat.press(PlanCb(template="feedback", plan="1m").pack())

    await chat.say("123456:" + "Z" * 35)  # unknown token
    assert t("uz", "error.invalid_bot_token") in chat.session.of(EditMessageText)[-1].text
    await chat.say(TOKEN)  # still in the token step
    assert "@my_feedback_bot" in chat.session.of(EditMessageText)[-1].text


async def test_insufficient_funds_ends_the_flow(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.press(PlanCb(template="feedback", plan="1m").pack())
    await chat.say(TOKEN)
    assert t("uz", "error.insufficient_funds") in chat.session.of(EditMessageText)[-1].text
    assert world.db.state.bots == {}
    chat.session.clear()
    await chat.say(TOKEN)  # no longer treated as a token
    assert chat.session.of(DeleteMessage) == []


@pytest.mark.parametrize(
    "forged",
    [
        TemplateCb(code="casino").pack(),
        PlanCb(template="feedback", plan="free-forever").pack(),
        PlanCb(template="nope", plan="1m").pack(),
        TopupCb(provider="paypal").pack(),
        "garbage",
    ],
)
async def test_forged_callbacks_change_nothing(
    chat: Conversation, world: World, forged: str
) -> None:
    await chat.say("/start")
    chat.session.clear()
    await chat.press(forged)
    await chat.say(TOKEN)
    assert world.db.state.bots == {}
    assert chat.session.of(DeleteMessage) == []


async def test_checkout_topup(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.say(t("uz", "menu.topup"))
    keyboard = chat.session.last_message().reply_markup
    assert keyboard is not None
    assert len(keyboard.inline_keyboard) == 2  # checkout and HUMO are both configured

    await chat.press(TopupCb(provider="checkout").pack())
    await chat.say("abc")
    assert t("uz", "topup.bad_amount") in chat.session.last_message().text
    await chat.say("50 000")
    reply = chat.session.last_message()
    assert "50 000 UZS" in reply.text
    url = reply.reply_markup.inline_keyboard[0][0].url  # type: ignore[union-attr]
    assert url is not None
    assert url.startswith("https://checkout.uz/pay/")
    [deposit] = world.db.state.deposits.values()
    assert deposit.amount == Money.from_uzs(50_000)


async def test_topup_below_minimum_is_explained(chat: Conversation) -> None:
    await chat.say("/start")
    await chat.press(TopupCb(provider="checkout").pack())
    await chat.say("500")
    assert "1 000 UZS" in chat.session.last_message().text


async def test_humo_topup_shows_exact_amount_and_card(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.press(TopupCb(provider="humo").pack())
    await chat.say("20000")
    text = chat.session.last_message().text
    [deposit] = world.db.state.deposits.values()
    assert deposit.amount.format_uzs() in text
    assert "9860 1234 1234 1234" in text


async def test_my_bots_lists_owned_bots(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.say(t("uz", "menu.my_bots"))
    assert t("uz", "bots.list_empty") in chat.session.last_message().text

    world.fund(4242, PRICE)
    await chat.press(PlanCb(template="feedback", plan="1m").pack())
    await chat.say(TOKEN)
    await chat.say(t("uz", "menu.my_bots"))
    assert "@my_feedback_bot" in chat.session.last_message().text


async def test_language_switch(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.press(LanguageCb(code="ru").pack())
    [user] = world.db.state.users.values()
    assert user.language == "ru"
    await chat.say(t("ru", "menu.balance"))  # Russian menu labels now work
    assert "Ваш баланс" in chat.session.last_message().text


async def test_banned_user_is_stopped(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    [user] = world.db.state.users.values()
    user.ban()
    chat.session.clear()
    await chat.say(t("uz", "menu.balance"))
    assert [m.text for m in chat.session.of(SendMessage)] == [t("uz", "error.user_banned")]


async def test_cancel_leaves_any_flow(chat: Conversation, world: World) -> None:
    await chat.say("/start")
    await chat.press(PlanCb(template="feedback", plan="1m").pack())
    await chat.say("/cancel")
    chat.session.clear()
    await chat.say(TOKEN)
    assert chat.session.of(DeleteMessage) == []
    assert world.db.state.users[next(iter(world.db.state.users))].telegram_id == TelegramUserId(
        4242
    )


async def own_bot(chat: Conversation, world: World) -> str:
    """Create the user's feedback bot through the real flow; returns its id."""
    await chat.say("/start")
    world.fund(4242, PRICE)
    await chat.press(PlanCb(template="feedback", plan="1m").pack())
    await chat.say(TOKEN)
    [bot] = world.db.state.bots.values()
    return str(bot.id)


async def test_renew_from_my_bots(chat: Conversation, world: World) -> None:
    bot_id = await own_bot(chat, world)
    world.fund(4242, PRICE)
    await chat.say(t("uz", "menu.my_bots"))
    markup = chat.session.last_message().reply_markup
    assert markup is not None
    [[button]] = markup.inline_keyboard  # type: ignore[union-attr]
    assert button.text == "🔄 @my_feedback_bot - uzaytirish"
    assert button.callback_data == RenewCb(bot=bot_id).pack()

    await chat.press(button.callback_data)
    card = chat.session.last_message()
    assert "@my_feedback_bot" in card.text
    assert t("uz", "bots.status.active") in card.text

    await chat.press(RenewPlanCb(bot=bot_id, plan="1m").pack())
    [bot] = world.db.state.bots.values()
    assert bot.paid_until == world.clock.now() + 2 * DEFAULT_CATALOG.plan("1m").period
    assert world.db.balance(bot.owner_id) == 0
    done = chat.session.of(EditMessageText)[-1].text
    assert done.startswith("✅ @my_feedback_bot obunasi")
    assert t("uz", "bots.reactivated").strip() not in done


async def test_renewing_a_suspended_bot_revives_it(chat: Conversation, world: World) -> None:
    bot_id = await own_bot(chat, world)
    [bot] = world.db.state.bots.values()
    bot.status = BotStatus.SUSPENDED
    world.telegram.webhooks.clear()
    world.fund(4242, PRICE)

    await chat.press(RenewPlanCb(bot=bot_id, plan="1m").pack())

    assert world.db.state.bots[bot.id].status is BotStatus.ACTIVE
    assert TOKEN in world.telegram.webhooks
    assert t("uz", "bots.reactivated").strip() in chat.session.of(EditMessageText)[-1].text


async def test_double_tap_charges_once(chat: Conversation, world: World) -> None:
    bot_id = await own_bot(chat, world)
    world.fund(4242, PRICE * 2)
    plan = RenewPlanCb(bot=bot_id, plan="1m").pack()
    await chat.press(plan, message_id=500)
    await chat.press(plan, message_id=500)
    [bot] = world.db.state.bots.values()
    assert world.db.balance(bot.owner_id) == PRICE.tiyin
    assert chat.session.last_message().text == t("uz", "error.renewal_already_applied")


async def test_renewal_without_funds_is_explained(chat: Conversation, world: World) -> None:
    bot_id = await own_bot(chat, world)
    await chat.press(RenewPlanCb(bot=bot_id, plan="1m").pack())
    assert chat.session.last_message().text == t("uz", "error.insufficient_funds")


@pytest.mark.parametrize(
    "forged",
    [
        RenewCb(bot="00000000-0000-0000-0000-000000000000").pack(),
        RenewCb(bot="not-a-uuid").pack(),
        RenewPlanCb(bot="not-a-uuid", plan="1m").pack(),
    ],
)
async def test_forged_renewals_change_nothing(
    chat: Conversation, world: World, forged: str
) -> None:
    await own_bot(chat, world)
    world.fund(4242, PRICE)
    chat.session.clear()
    await chat.press(forged)
    [bot] = world.db.state.bots.values()
    assert world.db.balance(bot.owner_id) == PRICE.tiyin
    assert chat.session.of(SendMessage) == []


async def test_someone_elses_bot_cannot_be_renewed(chat: Conversation, world: World) -> None:
    bot_id = await own_bot(chat, world)
    intruder = chat.as_user(5151, "Intruder")
    await intruder.say("/start")
    world.fund(5151, PRICE)
    chat.session.clear()
    await intruder.press(RenewCb(bot=bot_id).pack())
    assert chat.session.of(SendMessage) == []  # no renewal card for someone else's bot
    await intruder.press(RenewPlanCb(bot=bot_id, plan="1m").pack())
    assert chat.session.last_message().text == t("uz", "error.not_found")
    [bot] = world.db.state.bots.values()
    assert bot.paid_until == world.clock.now() + DEFAULT_CATALOG.plan("1m").period
