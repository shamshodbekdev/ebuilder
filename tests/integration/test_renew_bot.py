"""Bot renewal against real PostgreSQL: concurrent renewals never lose paid time."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest

from ebuilder.application.bots.catalog import DEFAULT_CATALOG
from ebuilder.application.bots.renew_bot import (
    RenewalAlreadyAppliedError,
    RenewBot,
    RenewBotCommand,
)
from ebuilder.application.bots.webhooks import BotWebhooks
from ebuilder.domain.billing.entities import EntryKind, LedgerEntry
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.infrastructure.db.repositories.bots import SqlBotRepository
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from ebuilder.infrastructure.security.token_cipher import AesGcmTokenCipher
from tests.fakes import FakeClock, FakeTelegramApi

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)
CIPHER = AesGcmTokenCipher(b"c" * 32)
MONTH = DEFAULT_CATALOG.plan("1m")
PRICE = DEFAULT_CATALOG.template("feedback").price(MONTH)


async def setup(
    factory: async_sessionmaker[AsyncSession], owner: User, *, funds: int, left: timedelta
) -> Bot:
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=880001,
        username="renew_me_bot",
        template_code="feedback",
        token_ciphertext=CIPHER.encrypt("880001:" + "R" * 35),
        token_fingerprint="f" * 16,
        webhook_id="r" * 24,
        status=BotStatus.ACTIVE,
        paid_until=NOW + left,
    )
    async with SqlAlchemyUnitOfWork(factory) as uow:
        await uow.bots.add(bot)
        await uow.ledger.post(
            LedgerEntry.credit(
                user_id=owner.id, amount=PRICE * funds, kind=EntryKind.ADJUSTMENT, key="adj:fund"
            )
        )
        await uow.commit()
    return bot


def renewer(factory: async_sessionmaker[AsyncSession]) -> RenewBot:
    return RenewBot(
        SqlAlchemyUnitOfWork(factory),
        FakeTelegramApi(),
        CIPHER,
        BotWebhooks("https://ebuilder.uz", b"w" * 32),
        DEFAULT_CATALOG,
        FakeClock(NOW),
    )


def overlap_locked_reads(monkeypatch: pytest.MonkeyPatch, parties: int) -> None:
    """Make every renewal transaction reach its locked read at the same moment."""
    barrier = asyncio.Barrier(parties)
    real_get = SqlBotRepository.get

    async def synced(
        self: SqlBotRepository, bot_id: BotId, *, for_update: bool = False
    ) -> Bot | None:
        if for_update:
            await barrier.wait()
        return await real_get(self, bot_id, for_update=for_update)

    monkeypatch.setattr(SqlBotRepository, "get", synced)


async def state(factory: async_sessionmaker[AsyncSession], bot: Bot) -> tuple[datetime, int]:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        loaded = await uow.bots.get(bot.id)
        balance = await uow.ledger.balance(bot.owner_id)
    assert loaded is not None
    return loaded.paid_until, balance.amount.tiyin


async def test_concurrent_renewals_each_add_their_period(
    session_factory: async_sessionmaker[AsyncSession],
    make_user: Callable[..., Awaitable[User]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await make_user()
    bot = await setup(session_factory, owner, funds=3, left=timedelta(days=2))
    overlap_locked_reads(monkeypatch, 3)

    await asyncio.gather(
        *(
            renewer(session_factory)(RenewBotCommand(owner.id, bot.id, "1m", f"r:{i}"))  # type: ignore[arg-type]
            for i in range(3)
        )
    )

    paid_until, balance = await state(session_factory, bot)
    assert paid_until == NOW + timedelta(days=2) + 3 * MONTH.period  # no lost update
    assert balance == 0


async def test_repeated_request_is_charged_once(
    session_factory: async_sessionmaker[AsyncSession],
    make_user: Callable[..., Awaitable[User]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = await make_user()
    bot = await setup(session_factory, owner, funds=5, left=timedelta(days=2))
    overlap_locked_reads(monkeypatch, 5)

    results = await asyncio.gather(
        *(
            renewer(session_factory)(RenewBotCommand(owner.id, bot.id, "1m", "same-button"))  # type: ignore[arg-type]
            for _ in range(5)
        ),
        return_exceptions=True,
    )

    assert sum(isinstance(r, RenewalAlreadyAppliedError) for r in results) == 4
    paid_until, balance = await state(session_factory, bot)
    assert paid_until == NOW + timedelta(days=2) + MONTH.period
    assert balance == PRICE.tiyin * 4
