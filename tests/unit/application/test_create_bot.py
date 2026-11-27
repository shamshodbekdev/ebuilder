from __future__ import annotations

from datetime import timedelta

import pytest

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.application.bots.create_bot import (
    ABANDONED_RESERVATION_AGE,
    BotAlreadyRegisteredError,
    BotProvisioningError,
    CreateBot,
    CreateBotCommand,
)
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.application.ports.telegram import InvalidBotTokenError
from ebuilder.domain.billing.entities import EntryKind, InsufficientFundsError
from ebuilder.domain.bots.catalog import UnknownPlanError, UnknownTemplateError
from ebuilder.domain.bots.entities import BotStatus
from ebuilder.domain.shared.errors import NotFoundError
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import UserBannedError, UserId
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeClock, FakeDatabase, FakeTelegramApi, FakeUnitOfWork

TOKEN = "777000111:" + "B" * 35
PRICE_1M = DEFAULT_CATALOG.template("referral").price(DEFAULT_CATALOG.plan("1m"))


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def telegram() -> FakeTelegramApi:
    api = FakeTelegramApi()
    api.register(TOKEN, 777000111, "shop_helper_bot")
    return api


@pytest.fixture
def cipher() -> AesGcmTokenCipher:
    return AesGcmTokenCipher(b"c" * 32)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def webhooks() -> BotWebhooks:
    return BotWebhooks("https://ebuilder.uz", b"w" * 32)


@pytest.fixture
def create(
    db: FakeDatabase,
    telegram: FakeTelegramApi,
    cipher: AesGcmTokenCipher,
    webhooks: BotWebhooks,
    clock: FakeClock,
) -> CreateBot:
    return CreateBot(FakeUnitOfWork(db), telegram, cipher, webhooks, DEFAULT_CATALOG, clock)


def funded_user(db: FakeDatabase, amount: Money = PRICE_1M) -> UserId:
    user = db.add_user()
    assert user.id
    db.state.balances[user.id] = amount.tiyin
    return user.id


def command(owner: UserId, **kw: str) -> CreateBotCommand:
    fields = {"template_code": "referral", "plan_code": "1m", "token": TOKEN, "request_id": "1:1"}
    fields.update(kw)
    return CreateBotCommand(owner_id=owner, **fields)


async def test_happy_path_charges_once_and_registers_webhook(
    db: FakeDatabase,
    create: CreateBot,
    telegram: FakeTelegramApi,
    cipher: AesGcmTokenCipher,
    webhooks: BotWebhooks,
    clock: FakeClock,
) -> None:
    owner = funded_user(db, PRICE_1M + Money.from_uzs(5_000))
    created = await create(command(owner, token=f"  {TOKEN}\n"))

    bot = db.state.bots[created.bot_id]
    assert bot.status is BotStatus.ACTIVE
    assert bot.username == "shop_helper_bot"
    assert bot.paid_until == clock.now() + timedelta(days=30)
    # The token is stored only encrypted.
    assert TOKEN.encode() not in bot.token_ciphertext
    assert cipher.decrypt(bot.token_ciphertext) == TOKEN
    # Webhook points at the opaque id, protected by the derived secret.
    hook = telegram.webhooks[TOKEN]
    assert hook["url"] == webhooks.url(bot.webhook_id)
    assert hook["secret_token"] == webhooks.secret(bot.webhook_id)
    assert TOKEN not in str(hook["url"])
    # Exactly one debit, priced by the server.
    [entry] = db.state.entries
    assert (entry.kind, entry.amount, entry.bot_id) == (
        EntryKind.BOT_PURCHASE,
        -PRICE_1M.tiyin,
        created.bot_id,
    )
    assert created.balance_after == Money.from_uzs(5_000)


async def test_longer_plans_are_discounted(db: FakeDatabase, create: CreateBot) -> None:
    price_3m = DEFAULT_CATALOG.template("referral").price(DEFAULT_CATALOG.plan("3m"))
    owner = funded_user(db, price_3m)
    created = await create(command(owner, plan_code="3m"))
    assert created.price == price_3m < PRICE_1M * 3


async def test_insufficient_funds_is_detected_before_touching_telegram(
    db: FakeDatabase, create: CreateBot, telegram: FakeTelegramApi
) -> None:
    owner = funded_user(db, PRICE_1M - Money.from_uzs(1))
    with pytest.raises(InsufficientFundsError):
        await create(command(owner))
    assert telegram.webhooks == {}
    assert db.state.bots == {}


async def test_balance_race_rolls_back_webhook(
    db: FakeDatabase,
    create: CreateBot,
    telegram: FakeTelegramApi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Pre-check passes, but money is spent elsewhere before the debit commits."""
    owner = funded_user(db)
    real_set_webhook = telegram.set_webhook

    async def set_webhook_then_drain(token: str, **kw: object) -> None:
        await real_set_webhook(token, **kw)  # type: ignore[arg-type]
        db.state.balances[owner] = 0  # concurrent purchase committed meanwhile

    monkeypatch.setattr(telegram, "set_webhook", set_webhook_then_drain)
    with pytest.raises(InsufficientFundsError):
        await create(command(owner))
    assert telegram.deleted == [TOKEN]
    assert TOKEN not in telegram.webhooks
    # The reservation is released (kept as history) and nothing was charged.
    assert [b.status for b in db.state.bots.values()] == [BotStatus.DELETED]
    assert db.state.entries == []


async def test_invalid_token_changes_nothing(db: FakeDatabase, create: CreateBot) -> None:
    owner = funded_user(db)
    with pytest.raises(InvalidBotTokenError):
        await create(command(owner, token="123456:" + "Z" * 35))
    assert db.state.entries == []


@pytest.mark.parametrize("failure", ["fail_get_me", "fail_set_webhook"])
async def test_telegram_outage_is_a_provisioning_error_without_charge(
    db: FakeDatabase, create: CreateBot, telegram: FakeTelegramApi, failure: str
) -> None:
    owner = funded_user(db)
    setattr(telegram, failure, True)
    with pytest.raises(BotProvisioningError):
        await create(command(owner))
    assert db.state.entries == []
    assert db.balance(owner) == PRICE_1M.tiyin
    assert all(b.status is BotStatus.DELETED for b in db.state.bots.values())
    # The released reservation does not block a retry once Telegram is back.
    setattr(telegram, failure, False)
    await create(command(owner, request_id="1:2"))


async def test_bot_already_live_is_rejected(db: FakeDatabase, create: CreateBot) -> None:
    owner = funded_user(db, PRICE_1M * 2)
    await create(command(owner))
    with pytest.raises(BotAlreadyRegisteredError) as own:
        await create(command(owner, request_id="1:2"))
    assert own.value.owned_by_requester

    stranger = funded_user(db)
    with pytest.raises(BotAlreadyRegisteredError) as other:
        await create(command(stranger, request_id="2:1"))
    assert not other.value.owned_by_requester
    assert len(db.state.entries) == 1


async def test_deleted_bot_can_be_attached_again(db: FakeDatabase, create: CreateBot) -> None:
    owner = funded_user(db, PRICE_1M * 2)
    first = await create(command(owner))
    db.state.bots[first.bot_id].status = BotStatus.DELETED
    second = await create(command(owner, request_id="1:2"))
    assert second.bot_id != first.bot_id


async def test_unknown_codes_and_inactive_users(db: FakeDatabase, create: CreateBot) -> None:
    owner = funded_user(db)
    with pytest.raises(UnknownTemplateError):
        await create(command(owner, template_code="casino"))
    with pytest.raises(UnknownPlanError):
        await create(command(owner, plan_code="forever"))
    with pytest.raises(NotFoundError):
        await create(command(UserId(999)))
    banned = db.add_user(telegram_id=55, banned=True)
    assert banned.id
    with pytest.raises(UserBannedError):
        await create(command(banned.id))


async def test_pending_reservation_blocks_a_concurrent_attempt(
    db: FakeDatabase, create: CreateBot, clock: FakeClock
) -> None:
    owner = funded_user(db, PRICE_1M * 2)
    await create(command(owner))
    [bot] = db.state.bots.values()
    bot.status = BotStatus.PENDING  # another request is mid-provisioning
    bot.created_at = clock.now()
    with pytest.raises(BotAlreadyRegisteredError):
        await create(command(owner, request_id="1:2"))


async def test_abandoned_reservation_is_taken_over(
    db: FakeDatabase, create: CreateBot, clock: FakeClock
) -> None:
    owner = funded_user(db, PRICE_1M * 2)
    await create(command(owner))
    [old] = db.state.bots.values()
    old.status = BotStatus.PENDING  # a crashed request never finished
    old.created_at = clock.now() - ABANDONED_RESERVATION_AGE - timedelta(seconds=1)

    created = await create(command(owner, request_id="1:2"))
    assert db.state.bots[old.id].status is BotStatus.DELETED
    assert db.state.bots[created.bot_id].status is BotStatus.ACTIVE


async def test_reused_request_id_never_charges_twice(
    db: FakeDatabase, create: CreateBot, telegram: FakeTelegramApi
) -> None:
    owner = funded_user(db, PRICE_1M * 2)
    first = await create(command(owner))
    db.state.bots[first.bot_id].status = BotStatus.DELETED  # bot removed, user retries
    with pytest.raises(BotAlreadyRegisteredError):
        await create(command(owner))  # same request id as the first purchase
    assert len(db.state.entries) == 1
    assert telegram.deleted == [TOKEN]
