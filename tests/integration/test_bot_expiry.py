"""Subscription expiry and the daily summary against real PostgreSQL."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import select

from ebuilder.application.bots.expiry import SuspendExpiredBots
from ebuilder.application.notifications.daily_summary import QueueDailySummary
from ebuilder.domain.billing.entities import Deposit, DepositId, DepositStatus, PaymentProvider
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.money import Money
from ebuilder.domain.users.entities import TelegramUserId
from ebuilder.infrastructure.db.models import NotificationModel
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeClock, FakeTelegramApi

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 28, 4, 0, tzinfo=UTC)
CIPHER = AesGcmTokenCipher(b"c" * 32)


def token(n: int) -> str:
    return f"{700 + n}:{'A' * 35}"


async def add_bots(
    factory: async_sessionmaker[AsyncSession],
    owner: User,
    plan: list[tuple[BotStatus, timedelta]],
) -> list[Bot]:
    """Insert one bot per (status, paid_until - NOW) entry."""
    assert owner.id
    bots = [
        Bot(
            id=BotId(uuid4()),
            owner_id=owner.id,
            telegram_bot_id=700 + n,
            username=f"exp{n}_bot",
            template_code="feedback",
            token_ciphertext=CIPHER.encrypt(token(n)),
            token_fingerprint="f" * 16,
            webhook_id=f"{n:024d}",
            status=status,
            paid_until=NOW + offset,
        )
        for n, (status, offset) in enumerate(plan)
    ]
    async with SqlAlchemyUnitOfWork(factory) as uow:
        for bot in bots:
            await uow.bots.add(bot)
        await uow.commit()
    return bots


async def status_of(factory: async_sessionmaker[AsyncSession], bot: Bot) -> BotStatus:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        loaded = await uow.bots.get(bot.id)
    assert loaded is not None
    return loaded.status


async def notification_kinds(factory: async_sessionmaker[AsyncSession]) -> list[str]:
    async with factory() as session:
        return list(await session.scalars(select(NotificationModel.kind)))


async def test_only_expired_active_bots_are_listed_and_locked(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    owner = await make_user()
    bots = await add_bots(
        session_factory,
        owner,
        [
            (BotStatus.ACTIVE, -timedelta(hours=2)),
            (BotStatus.ACTIVE, timedelta(0)),  # expires exactly now
            (BotStatus.ACTIVE, timedelta(seconds=1)),  # still paid
            (BotStatus.PENDING, -timedelta(days=1)),
            (BotStatus.DISABLED, -timedelta(days=1)),
        ],
    )
    async with SqlAlchemyUnitOfWork(session_factory) as holder:
        listed = await holder.bots.list_expired(NOW, limit=10)
        assert [b.id for b in listed] == [bots[0].id, bots[1].id]  # oldest expiry first
        async with SqlAlchemyUnitOfWork(session_factory) as other:
            # Locked rows are skipped rather than waited for.
            assert await asyncio.wait_for(other.bots.list_expired(NOW, limit=10), 5) == []


async def test_concurrent_runs_suspend_each_bot_once(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    owner = await make_user()
    expired = await add_bots(
        session_factory, owner, [(BotStatus.ACTIVE, -timedelta(minutes=n + 1)) for n in range(9)]
    )
    telegram = FakeTelegramApi()

    def job() -> SuspendExpiredBots:
        return SuspendExpiredBots(
            SqlAlchemyUnitOfWork(session_factory), telegram, CIPHER, FakeClock(NOW), batch_size=2
        )

    reports = await asyncio.gather(*(job()() for _ in range(4)))

    assert sum(r.suspended for r in reports) == 9
    assert sorted(telegram.deleted) == sorted(token(n) for n in range(9))
    assert {await status_of(session_factory, b) for b in expired} == {BotStatus.SUSPENDED}
    assert await notification_kinds(session_factory) == ["bot_suspended"] * 9


async def test_daily_summary_queries(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    admin = await make_user(6586600123)
    assert admin.id
    await add_bots(
        session_factory,
        admin,
        [
            (BotStatus.ACTIVE, timedelta(days=10)),
            (BotStatus.ACTIVE, timedelta(days=1)),
            (BotStatus.SUSPENDED, -timedelta(hours=1)),
            (BotStatus.SUSPENDED, -timedelta(hours=5)),
            (BotStatus.SUSPENDED, -timedelta(days=2)),
            (BotStatus.DELETED, -timedelta(hours=1)),
        ],
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        for uzs, age, status in (
            (40_000, timedelta(hours=2), DepositStatus.SUCCEEDED),
            (10_000, timedelta(hours=23), DepositStatus.SUCCEEDED),
            (99_000, timedelta(days=2), DepositStatus.SUCCEEDED),
            (55_000, timedelta(hours=1), DepositStatus.PENDING),
        ):
            at = NOW - age
            await uow.deposits.add(
                Deposit(
                    id=DepositId(uuid4()),
                    user_id=admin.id,
                    provider=PaymentProvider.CHECKOUT,
                    amount=Money.from_uzs(uzs),
                    status=status,
                    created_at=at,
                    expires_at=at + timedelta(hours=1),
                    paid_at=at if status is DepositStatus.SUCCEEDED else None,
                )
            )
        await uow.commit()

    assert await QueueDailySummary(
        SqlAlchemyUnitOfWork(session_factory), FakeClock(NOW), admin=TelegramUserId(6586600123)
    )()

    async with session_factory() as session:
        row = await session.scalar(select(NotificationModel))
    assert row is not None
    assert (row.kind, row.user_id, row.dedupe_key) == (
        "daily_summary",
        admin.id,
        "daily_summary:2026-11-28",
    )
    assert row.payload == {
        "day": "2026-11-28",
        "active": 2,
        "expiring_soon": 1,
        "ended": 2,
        "ended_usernames": "exp2_bot exp3_bot",
        "deposits": 2,
        "revenue": Money.from_uzs(50_000).tiyin,
    }
