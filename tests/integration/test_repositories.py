from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from alembic import command

from ebuilder.application.ports.repositories import (
    DuplicateBotError,
    DuplicateDepositError,
    DuplicateUserError,
)
from ebuilder.application.users.register_user import RegisterUser, TelegramProfile
from ebuilder.domain.billing.entities import Deposit, DepositStatus, PaymentProvider
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import TelegramUserId, User
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from alembic.config import Config
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import UserId

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def new_bot(owner_id: UserId, *, telegram_bot_id: int = 555, webhook: str | None = None) -> Bot:
    return Bot(
        id=BotId(uuid4()),
        owner_id=owner_id,
        telegram_bot_id=telegram_bot_id,
        username="sample_shop_bot",
        template_code="referral",
        token_ciphertext=b"\x00\x01ciphertext",
        token_fingerprint="ab12cd34",
        webhook_id=webhook or uuid4().hex,
        status=BotStatus.ACTIVE,
        paid_until=NOW + timedelta(days=31),
    )


async def test_user_round_trip(uow: SqlAlchemyUnitOfWork) -> None:
    async with uow:
        added = await uow.users.add(
            User(telegram_id=TelegramUserId(1001), first_name="Ali", username="ali", language="ru")
        )
        await uow.commit()
    async with uow:
        loaded = await uow.users.get_by_telegram_id(TelegramUserId(1001))
        assert loaded == added
        assert loaded.created_at is not None
        loaded.ban()
        await uow.users.save(loaded)
        await uow.commit()
    async with uow:
        assert added.id is not None
        reloaded = await uow.users.get(added.id)
        assert reloaded
        assert reloaded.is_banned


async def test_duplicate_telegram_id_is_rejected(
    uow: SqlAlchemyUnitOfWork, make_user: Callable[..., Awaitable[User]]
) -> None:
    await make_user(telegram_id=5)
    async with uow:
        with pytest.raises(DuplicateUserError):
            await uow.users.add(User(telegram_id=TelegramUserId(5), first_name="dup"))


async def test_uncommitted_changes_are_rolled_back(uow: SqlAlchemyUnitOfWork) -> None:
    async with uow:
        await uow.users.add(User(telegram_id=TelegramUserId(77), first_name="ghost"))
    async with uow:
        assert await uow.users.get_by_telegram_id(TelegramUserId(77)) is None


async def test_repositories_are_unreachable_outside_the_block(uow: SqlAlchemyUnitOfWork) -> None:
    with pytest.raises(RuntimeError, match="not active"):
        _ = uow.users


async def test_bot_round_trip_and_lookups(
    uow: SqlAlchemyUnitOfWork, make_user: Callable[..., Awaitable[User]]
) -> None:
    owner = await make_user()
    assert owner.id
    bot = new_bot(owner.id)
    async with uow:
        await uow.bots.add(bot)
        await uow.commit()
    async with uow:
        assert await uow.bots.get_by_webhook_id(bot.webhook_id) == bot
        assert await uow.bots.get_live_by_telegram_id(555) == bot
        assert [b.id for b in await uow.bots.list_by_owner(owner.id)] == [bot.id]


async def test_telegram_bot_can_be_reregistered_only_after_deletion(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    owner = await make_user()
    assert owner.id
    first = new_bot(owner.id)
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.bots.add(first)
        await uow.commit()

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        with pytest.raises(DuplicateBotError, match="uq_bots_telegram_bot_id_live"):
            await uow.bots.add(new_bot(owner.id))

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        first.delete()
        await uow.bots.save(first)
        await uow.bots.add(new_bot(owner.id))
        await uow.commit()
        assert await uow.bots.list_by_owner(owner.id) != []


async def test_deposit_round_trip_and_external_id_uniqueness(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id

    def deposit() -> Deposit:
        assert user.id
        return Deposit.create(
            user_id=user.id,
            provider=PaymentProvider.CHECKOUT,
            amount=Money(10_000),
            now=NOW,
            ttl=timedelta(minutes=15),
        )

    first, second = deposit(), deposit()
    first.attach_external_id("inv-1")
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.deposits.add(first)
        await uow.commit()

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        found = await uow.deposits.get_by_external_id(PaymentProvider.CHECKOUT, "inv-1")
        assert found == first
        assert found.status is DepositStatus.PENDING

    # The same provider transaction can never settle a second deposit (replay protection).
    second.attach_external_id("inv-1")
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        with pytest.raises(DuplicateDepositError, match="uq_deposits_provider_external_id"):
            await uow.deposits.add(second)


def test_migrations_downgrade_and_upgrade_cleanly(alembic_cfg: Config, migrated: None) -> None:
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


async def test_concurrent_first_contact_creates_one_user(
    session_factory: async_sessionmaker[AsyncSession],
) -> None:
    """A double-tapped /start: both requests must end with the same single user."""
    profile = TelegramProfile(telegram_id=31337, first_name="A", username=None, language_code="uz")
    users = await asyncio.gather(
        *(RegisterUser(SqlAlchemyUnitOfWork(session_factory))(profile) for _ in range(8))
    )
    assert len({u.id for u in users}) == 1
