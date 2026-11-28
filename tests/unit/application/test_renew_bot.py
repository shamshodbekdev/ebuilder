from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.application.bots.create_bot import BotProvisioningError
from ebuilder.application.bots.renew_bot import (
    BotNotRenewableError,
    RenewalAlreadyAppliedError,
    RenewBot,
    RenewBotCommand,
)
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.application.ports.telegram import InvalidBotTokenError, TelegramApiError
from ebuilder.domain.billing.entities import EntryKind, InsufficientFundsError
from ebuilder.domain.bots.catalog import UnknownPlanError
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.errors import NotFoundError
from ebuilder.domain.users.entities import UserBannedError
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeClock, FakeDatabase, FakeTelegramApi, FakeUnitOfWork

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.domain.users.entities import User

TOKEN = "777000999:" + "E" * 35
MONTH = DEFAULT_CATALOG.plan("1m")
PRICE = DEFAULT_CATALOG.template("feedback").price(MONTH)
WEBHOOKS = BotWebhooks("https://ebuilder.uz", b"w" * 32)
CIPHER = AesGcmTokenCipher(b"c" * 32)


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def telegram() -> FakeTelegramApi:
    return FakeTelegramApi()


@pytest.fixture
def owner(db: FakeDatabase) -> User:
    user = db.add_user(4242)
    assert user.id
    db.state.balances[user.id] = PRICE.tiyin * 3
    return user


def renew_with(db: FakeDatabase, telegram: FakeTelegramApi, clock: FakeClock) -> RenewBot:
    return RenewBot(FakeUnitOfWork(db), telegram, CIPHER, WEBHOOKS, DEFAULT_CATALOG, clock)


def add_bot(
    db: FakeDatabase, clock: FakeClock, owner: User, status: BotStatus, left: timedelta
) -> Bot:
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=777000999,
        username="my_feedback_bot",
        template_code="feedback",
        token_ciphertext=CIPHER.encrypt(TOKEN),
        token_fingerprint="f" * 16,
        webhook_id="w" * 24,
        status=status,
        paid_until=clock.now() + left,
    )
    db.state.bots[bot.id] = bot
    return bot


def cmd(owner: User, bot: Bot, plan: str = "1m", request: str = "1:10:1m") -> RenewBotCommand:
    assert owner.id
    return RenewBotCommand(owner_id=owner.id, bot_id=bot.id, plan_code=plan, request_id=request)


def renewals(db: FakeDatabase) -> Sequence[int]:
    return [e.amount for e in db.state.entries if e.kind is EntryKind.BOT_RENEWAL]


async def test_active_bot_keeps_its_remaining_time(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.ACTIVE, timedelta(days=5))
    renewed = await renew_with(db, telegram, clock)(cmd(owner, bot))

    assert renewed.paid_until == clock.now() + timedelta(days=5) + MONTH.period
    assert (renewed.price, renewed.reactivated) == (PRICE, False)
    assert renewed.balance_after.tiyin == PRICE.tiyin * 2
    assert db.state.bots[bot.id].paid_until == renewed.paid_until
    assert renewals(db) == [-PRICE.tiyin]
    assert telegram.webhooks == {}  # an active bot's webhook is already in place


async def test_suspended_bot_is_revived_from_now(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.SUSPENDED, -timedelta(days=10))
    renewed = await renew_with(db, telegram, clock)(cmd(owner, bot, plan="3m"))

    three = DEFAULT_CATALOG.plan("3m")
    assert renewed.paid_until == clock.now() + three.period  # lapsed time is not paid for
    assert renewed.reactivated
    assert renewed.price == DEFAULT_CATALOG.template("feedback").price(three)
    assert db.state.bots[bot.id].status is BotStatus.ACTIVE
    hook = telegram.webhooks[TOKEN]
    assert hook["url"] == WEBHOOKS.url(bot.webhook_id)
    assert hook["secret_token"] == WEBHOOKS.secret(bot.webhook_id)
    assert hook["allowed_updates"] == list(DEFAULT_CATALOG.template("feedback").allowed_updates)


async def test_same_button_is_charged_once(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.ACTIVE, timedelta(days=1))
    renew = renew_with(db, telegram, clock)
    first = await renew(cmd(owner, bot))
    with pytest.raises(RenewalAlreadyAppliedError):
        await renew(cmd(owner, bot))
    assert renewals(db) == [-PRICE.tiyin]
    assert db.state.bots[bot.id].paid_until == first.paid_until
    # A deliberate second renewal (another button) is a new charge.
    await renew(cmd(owner, bot, request="1:11:1m"))
    assert len(renewals(db)) == 2


async def test_insufficient_funds_charges_nothing_and_touches_no_webhook(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    assert owner.id
    db.state.balances[owner.id] = PRICE.tiyin - 1
    bot = add_bot(db, clock, owner, BotStatus.SUSPENDED, -timedelta(days=1))
    with pytest.raises(InsufficientFundsError):
        await renew_with(db, telegram, clock)(cmd(owner, bot))
    assert db.state.bots[bot.id].status is BotStatus.SUSPENDED
    assert telegram.webhooks == {}
    assert renewals(db) == []


async def test_other_owners_bot_looks_missing(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    stranger = db.add_user(999)
    bot = add_bot(db, clock, stranger, BotStatus.ACTIVE, timedelta(days=1))
    with pytest.raises(NotFoundError):
        await renew_with(db, telegram, clock)(cmd(owner, bot))
    missing = RenewBotCommand(owner.id, BotId(uuid4()), "1m", "r")  # type: ignore[arg-type]
    with pytest.raises(NotFoundError):
        await renew_with(db, telegram, clock)(missing)
    assert renewals(db) == []


@pytest.mark.parametrize("status", [BotStatus.PENDING, BotStatus.DELETED])
async def test_pending_or_deleted_bots_cannot_be_renewed(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User, status: BotStatus
) -> None:
    bot = add_bot(db, clock, owner, status, -timedelta(days=1))
    with pytest.raises(BotNotRenewableError):
        await renew_with(db, telegram, clock)(cmd(owner, bot))


async def test_disabled_bot_gains_time_but_stays_off(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.DISABLED, timedelta(days=1))
    renewed = await renew_with(db, telegram, clock)(cmd(owner, bot))
    assert not renewed.reactivated
    assert db.state.bots[bot.id].status is BotStatus.DISABLED


async def test_unknown_plan_and_banned_owner(
    db: FakeDatabase, clock: FakeClock, telegram: FakeTelegramApi, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.ACTIVE, timedelta(days=1))
    with pytest.raises(UnknownPlanError):
        await renew_with(db, telegram, clock)(cmd(owner, bot, plan="free-forever"))
    assert owner.id
    db.state.users[owner.id].ban()
    with pytest.raises(UserBannedError):
        await renew_with(db, telegram, clock)(cmd(owner, bot))
    assert renewals(db) == []


@pytest.mark.parametrize(
    ("error", "raised"),
    [
        (TelegramApiError("down"), BotProvisioningError),
        (InvalidBotTokenError("revoked"), InvalidBotTokenError),
    ],
    ids=["outage", "revoked"],
)
async def test_webhook_failure_charges_nothing(
    db: FakeDatabase,
    clock: FakeClock,
    telegram: FakeTelegramApi,
    owner: User,
    error: Exception,
    raised: type[Exception],
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.SUSPENDED, -timedelta(days=1))

    async def failing(*_: object, **__: object) -> None:
        raise error

    telegram.set_webhook = failing  # type: ignore[method-assign]
    with pytest.raises(raised):
        await renew_with(db, telegram, clock)(cmd(owner, bot))
    assert db.state.bots[bot.id].status is BotStatus.SUSPENDED
    assert renewals(db) == []


class _SpendsDuringWebhook(FakeTelegramApi):
    """The owner's balance is spent elsewhere while the webhook is being registered."""

    def __init__(self, db: FakeDatabase, *, revive: BotId | None = None) -> None:
        super().__init__()
        self._db, self._revive = db, revive

    async def set_webhook(self, token: str, **kw: object) -> None:
        await super().set_webhook(token, **kw)  # type: ignore[arg-type]
        for user in self._db.state.balances:
            self._db.state.balances[user] = 0
        if self._revive is not None:  # ...and a concurrent renewal revives the bot
            self._db.state.bots[self._revive].status = BotStatus.ACTIVE


async def test_failed_charge_removes_the_new_webhook(
    db: FakeDatabase, clock: FakeClock, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.SUSPENDED, -timedelta(days=1))
    telegram = _SpendsDuringWebhook(db)
    with pytest.raises(InsufficientFundsError):
        await renew_with(db, telegram, clock)(cmd(owner, bot))
    assert telegram.deleted == [TOKEN]
    assert TOKEN not in telegram.webhooks
    assert db.state.bots[bot.id].status is BotStatus.SUSPENDED


async def test_failed_charge_keeps_a_webhook_another_renewal_needs(
    db: FakeDatabase, clock: FakeClock, owner: User
) -> None:
    bot = add_bot(db, clock, owner, BotStatus.SUSPENDED, -timedelta(days=1))
    telegram = _SpendsDuringWebhook(db, revive=bot.id)
    with pytest.raises(InsufficientFundsError):
        await renew_with(db, telegram, clock)(cmd(owner, bot))
    assert telegram.deleted == []
    assert TOKEN in telegram.webhooks
