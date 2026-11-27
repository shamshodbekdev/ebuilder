"""CreateBot against real PostgreSQL: the reservation must make concurrent attaches safe."""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

import pytest

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.application.bots.create_bot import (
    BotAlreadyRegisteredError,
    CreateBot,
    CreateBotCommand,
)
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.domain.billing.entities import EntryKind, LedgerEntry
from ebuilder.domain.bots.entities import BotStatus
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeTelegramApi

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User, UserId

pytestmark = pytest.mark.integration

TOKEN = "777000222:" + "C" * 35
PRICE = DEFAULT_CATALOG.template("feedback").price(DEFAULT_CATALOG.plan("1m"))


async def fund(factory: async_sessionmaker[AsyncSession], user_id: UserId, times: int) -> None:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        await uow.ledger.post(
            LedgerEntry.credit(
                user_id=user_id,
                amount=PRICE * times,
                kind=EntryKind.REFERRAL_BONUS,
                key=f"referral:seed-{user_id}",
            )
        )
        await uow.commit()


def use_case(factory: async_sessionmaker[AsyncSession], telegram: FakeTelegramApi) -> CreateBot:
    return CreateBot(
        SqlAlchemyUnitOfWork(factory),
        telegram,
        AesGcmTokenCipher(b"c" * 32),
        BotWebhooks("https://ebuilder.uz", b"w" * 32),
        DEFAULT_CATALOG,
        SystemClock(),
    )


async def test_concurrent_attach_of_same_bot_has_one_winner_with_intact_webhook(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    telegram = FakeTelegramApi()
    telegram.register(TOKEN, 777000222, "race_test_bot")
    users = [await make_user() for _ in range(10)]
    for u in users:
        assert u.id
        await fund(session_factory, u.id, 1)

    async def attempt(user: User) -> bool:
        assert user.id
        try:
            await use_case(session_factory, telegram)(
                CreateBotCommand(user.id, "feedback", "1m", TOKEN, request_id=f"{user.id}:1")
            )
        except BotAlreadyRegisteredError:
            return False
        return True

    results = await asyncio.gather(*(attempt(u) for u in users))
    assert sum(results) == 1

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        live = await uow.bots.get_live_by_telegram_id(777000222)
        assert live is not None
        assert live.status is BotStatus.ACTIVE
        winner_balance = (await uow.ledger.balance(live.owner_id)).amount
        assert winner_balance.is_zero
        for u in users:
            assert u.id
            if u.id != live.owner_id:
                assert (await uow.ledger.balance(u.id)).amount == PRICE  # nobody else charged

    # The live bot's webhook is the one Telegram has, and nobody deleted it.
    webhooks = BotWebhooks("https://ebuilder.uz", b"w" * 32)
    assert telegram.webhooks[TOKEN]["url"] == webhooks.url(live.webhook_id)
    assert telegram.deleted == []


async def test_concurrent_purchases_never_overdraw(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    """One user, enough money for 2 bots, 5 different bots at once: exactly 2 succeed."""
    owner = await make_user()
    assert owner.id
    owner_id = owner.id
    await fund(session_factory, owner_id, 2)
    telegram = FakeTelegramApi()
    tokens = [f"77700030{i}:" + "D" * 35 for i in range(5)]
    for i, token in enumerate(tokens):
        telegram.register(token, 777000300 + i, f"multi_{i}_bot")

    async def attempt(i: int) -> bool:
        try:
            await use_case(session_factory, telegram)(
                CreateBotCommand(owner_id, "feedback", "1m", tokens[i], request_id=f"m:{i}")
            )
        except Exception:
            return False
        return True

    results = await asyncio.gather(*(attempt(i) for i in range(5)))
    assert sum(results) == 2
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert (await uow.ledger.balance(owner_id)).amount.is_zero
        active = [b for b in await uow.bots.list_by_owner(owner_id) if b.status is BotStatus.ACTIVE]
        assert len(active) == 2
    # Every loser that reached Telegram had its webhook removed again.
    assert len(telegram.webhooks) == 2
