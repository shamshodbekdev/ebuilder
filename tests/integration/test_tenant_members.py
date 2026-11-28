"""Tenant members and referrals against real PostgreSQL."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from ebuilder.application.ports.tenants import DuplicateMemberError
from ebuilder.application.tenants.members import JoinBot, JoinCommand
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.tenants.members import TenantMember
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 1, tzinfo=UTC)


@pytest.fixture
async def bot_id(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> BotId:
    owner = await make_user()
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=900001,
        username="ref_test_bot",
        template_code="referral",
        token_ciphertext=b"\x01x",
        token_fingerprint="f" * 16,
        webhook_id=uuid4().hex,
        status=BotStatus.ACTIVE,
        paid_until=T0 + timedelta(days=30),
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.bots.add(bot)
        await uow.commit()
    return bot.id


def member(bot_id: BotId, user: int, referrer: int | None = None, minute: int = 0) -> TenantMember:
    return TenantMember(
        bot_id=bot_id,
        telegram_user_id=user,
        first_name=f"U{user}",
        referrer_telegram_id=referrer,
        joined_at=T0 + timedelta(minutes=minute),
    )


async def test_round_trip_and_duplicates(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        added = await uow.members.add(member(bot_id, 1))
        await uow.commit()
    assert added.joined_at == T0
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.members.get(bot_id, 1) == added
        with pytest.raises(DuplicateMemberError):
            await uow.members.add(member(bot_id, 1))


async def test_leaderboard_query(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        for i, user in enumerate((1, 2, 3)):
            await uow.members.add(member(bot_id, user, minute=i))
        for i, (friend, ref) in enumerate(((10, 3), (11, 3), (12, 1), (13, 2))):
            await uow.members.add(member(bot_id, friend, ref, minute=10 + i))
        await uow.commit()
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        top = await uow.members.top_referrers(bot_id, limit=10)
        assert [(r.telegram_user_id, r.invited) for r in top] == [(3, 2), (1, 1), (2, 1)]
        assert await uow.members.invited_count(bot_id, 3) == 2
        assert await uow.members.count(bot_id) == 7
        assert await uow.members.count(bot_id, joined_since=T0 + timedelta(minutes=11)) == 3


async def test_self_referral_is_rejected_by_the_database(
    engine: AsyncEngine, session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    async with engine.begin() as conn:
        with pytest.raises(DBAPIError, match="ck_tenant_members_no_self_referral"):
            await conn.execute(
                text(
                    "INSERT INTO tenant_members (bot_id, telegram_user_id, first_name, "
                    "referrer_telegram_id) VALUES (:b, 5, 'x', 5)"
                ),
                {"b": bot_id},
            )


async def test_concurrent_starts_with_referral_count_once(
    session_factory: async_sessionmaker[AsyncSession], bot_id: BotId
) -> None:
    join = JoinBot(SqlAlchemyUnitOfWork(session_factory), SystemClock())
    await join(JoinCommand(bot_id, 1, "Referrer", None, "uz"))

    def attempt() -> Awaitable[object]:
        return JoinBot(SqlAlchemyUnitOfWork(session_factory), SystemClock())(
            JoinCommand(bot_id, 2, "Friend", None, "uz", start_payload="ref_1")
        )

    results = await asyncio.gather(*(attempt() for _ in range(8)))
    assert sum(r.credited_referrer == 1 for r in results) == 1  # type: ignore[attr-defined]
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.members.invited_count(bot_id, 1) == 1
        assert await uow.members.count(bot_id) == 2
