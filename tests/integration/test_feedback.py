"""Feedback persistence and the spam limit against real PostgreSQL."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError

from ebuilder.application.ports.tenants import DuplicateFeedbackError
from ebuilder.application.tenants.feedback import AcceptFeedback, AcceptFeedbackCommand
from ebuilder.application.tenants.members import JoinBot, JoinCommand, SetMemberBlocked
from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.tenants.feedback import (
    Feedback,
    FeedbackPolicy,
    FeedbackRateLimitedError,
)
from ebuilder.domain.tenants.members import TenantMember
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 1, tzinfo=UTC)


async def _make_bot(
    session_factory: async_sessionmaker[AsyncSession], owner: User, telegram_bot_id: int
) -> BotId:
    assert owner.id
    bot = Bot(
        id=BotId(uuid4()),
        owner_id=owner.id,
        telegram_bot_id=telegram_bot_id,
        username=f"fb_{telegram_bot_id}_bot",
        template_code="feedback",
        token_ciphertext=b"\x01x",
        token_fingerprint=f"{telegram_bot_id:016d}",
        webhook_id=uuid4().hex,
        status=BotStatus.ACTIVE,
        paid_until=T0 + timedelta(days=30),
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.bots.add(bot)
        await uow.commit()
    return bot.id


@pytest.fixture
async def bot_ids(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> tuple[BotId, BotId]:
    owner = await make_user()
    return (
        await _make_bot(session_factory, owner, 910001),
        await _make_bot(session_factory, owner, 910002),
    )


async def _member(session_factory: async_sessionmaker[AsyncSession], bot: BotId, user: int) -> None:
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.members.add(TenantMember(bot_id=bot, telegram_user_id=user, first_name="U"))
        await uow.commit()


def feedback(bot: BotId, sender: int, message: int, minute: int = 0) -> Feedback:
    return Feedback(
        bot_id=bot,
        sender_telegram_id=sender,
        sender_message_id=message,
        created_at=T0 + timedelta(minutes=minute),
    )


async def test_round_trip_and_owner_message_lookup(
    session_factory: async_sessionmaker[AsyncSession], bot_ids: tuple[BotId, BotId]
) -> None:
    bot, other = bot_ids
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        added = await uow.feedback.add(feedback(bot, 7, 1))
        assert added.id is not None
        assert added.created_at == T0
        added.mark_delivered(500)
        await uow.feedback.save(added)
        await uow.commit()
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        found = await uow.feedback.by_owner_message(bot, 500)
        assert found == added
        assert await uow.feedback.by_owner_message(other, 500) is None
        assert found is not None
        found.mark_answered(T0 + timedelta(hours=1))
        await uow.feedback.save(found)
        await uow.commit()
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert added.id is not None
        reloaded = await uow.feedback.get(added.id)
        assert reloaded is not None
        assert reloaded.answered_at == T0 + timedelta(hours=1)


async def test_same_sender_message_is_a_duplicate(
    session_factory: async_sessionmaker[AsyncSession], bot_ids: tuple[BotId, BotId]
) -> None:
    bot, other = bot_ids
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.feedback.add(feedback(bot, 7, 1))
        with pytest.raises(DuplicateFeedbackError):
            await uow.feedback.add(feedback(bot, 7, 1))
        # The savepoint kept the transaction usable; other keys are not duplicates.
        await uow.feedback.add(feedback(bot, 8, 1))
        await uow.feedback.add(feedback(other, 7, 1))
        await uow.commit()


async def test_owner_message_ids_are_unique_per_bot(
    session_factory: async_sessionmaker[AsyncSession], bot_ids: tuple[BotId, BotId]
) -> None:
    bot, other = bot_ids
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        for sender, target in ((7, bot), (8, other), (9, bot)):
            row = await uow.feedback.add(feedback(target, sender, 1))
            row.mark_delivered(500)
            if sender == 9:
                with pytest.raises(IntegrityError, match="uq_feedback_messages_owner_message"):
                    await uow.feedback.save(row)
            else:
                await uow.feedback.save(row)


@pytest.mark.parametrize(
    ("status", "owner_message_id", "answered", "constraint"),
    [
        ("delivered", None, False, "owner_message_iff_delivered"),
        ("pending", 5, False, "owner_message_iff_delivered"),
        ("failed", None, True, "answered_only_if_delivered"),
        ("lost", None, False, "status_valid"),
    ],
)
async def test_database_rejects_inconsistent_rows(
    engine: AsyncEngine,
    bot_ids: tuple[BotId, BotId],
    status: str,
    owner_message_id: int | None,
    answered: bool,
    constraint: str,
) -> None:
    async with engine.begin() as conn:
        with pytest.raises(DBAPIError, match=f"ck_feedback_messages_{constraint}"):
            await conn.execute(
                text(
                    "INSERT INTO feedback_messages (bot_id, sender_telegram_id, "
                    "sender_message_id, status, owner_message_id, answered_at) "
                    "VALUES (:b, 7, 1, :s, :o, CASE WHEN :a THEN now() END)"
                ),
                {"b": bot_ids[0], "s": status, "o": owner_message_id, "a": answered},
            )


async def test_sent_since_and_stats(
    session_factory: async_sessionmaker[AsyncSession], bot_ids: tuple[BotId, BotId]
) -> None:
    bot, other = bot_ids
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        rows = [await uow.feedback.add(feedback(bot, 7, m, minute=m)) for m in range(1, 5)]
        rows[0].mark_delivered(100)
        rows[0].mark_answered(T0 + timedelta(hours=1))
        rows[1].mark_delivered(101)
        rows[2].mark_failed()
        for row in rows[:3]:
            await uow.feedback.save(row)
        await uow.feedback.add(feedback(other, 7, 9, minute=3))
        await uow.commit()
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        sent = await uow.feedback.sent_since(bot, 7, T0 + timedelta(minutes=1))
        assert sent == [T0 + timedelta(minutes=2), T0 + timedelta(minutes=4)]  # failed excluded
        stats = await uow.feedback.stats(bot, since=T0 + timedelta(minutes=2))
        assert (stats.total, stats.since, stats.unanswered) == (3, 2, 1)


async def test_blocking_persists(
    session_factory: async_sessionmaker[AsyncSession], bot_ids: tuple[BotId, BotId]
) -> None:
    bot, _ = bot_ids
    await _member(session_factory, bot, 7)
    assert await SetMemberBlocked(SqlAlchemyUnitOfWork(session_factory), SystemClock())(
        bot, 7, blocked=True
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        member = await uow.members.get(bot, 7)
        assert member is not None
        assert member.blocked_at is not None


async def test_concurrent_messages_respect_the_spam_limit_exactly(
    session_factory: async_sessionmaker[AsyncSession], bot_ids: tuple[BotId, BotId]
) -> None:
    bot, _ = bot_ids
    await JoinBot(SqlAlchemyUnitOfWork(session_factory), SystemClock())(
        JoinCommand(bot, 7, "Spammer", None, "uz")
    )
    policy = FeedbackPolicy(max_messages=5, window=timedelta(minutes=10))

    async def attempt(message_id: int) -> bool:
        accept = AcceptFeedback(SqlAlchemyUnitOfWork(session_factory), SystemClock(), policy)
        try:
            return await accept(AcceptFeedbackCommand(bot, 7, message_id)) is not None
        except FeedbackRateLimitedError:
            return False

    # Without the member row lock, parallel requests all read "0 sent" and all pass.
    results = await asyncio.gather(*(attempt(i) for i in range(1, 13)))
    assert sum(results) == 5
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        sent = await uow.feedback.sent_since(bot, 7, T0)
        assert len(sent) == 5
