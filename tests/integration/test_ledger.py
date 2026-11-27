"""Ledger behaviour against real PostgreSQL, including concurrency."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from ebuilder.domain.billing.entities import (
    Deposit,
    EntryKind,
    InsufficientFundsError,
    LedgerEntry,
    PaymentProvider,
)
from ebuilder.domain.shared.money import Money
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User, UserId

pytestmark = pytest.mark.integration

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)


def bonus(user_id: UserId, amount: int, key: str) -> LedgerEntry:
    return LedgerEntry.credit(
        user_id=user_id, amount=Money(amount), kind=EntryKind.REFERRAL_BONUS, key=key
    )


def purchase(user_id: UserId, amount: int, key: str) -> LedgerEntry:
    return LedgerEntry.debit(
        user_id=user_id, amount=Money(amount), kind=EntryKind.BOT_PURCHASE, key=key
    )


async def post(
    factory: async_sessionmaker[AsyncSession], entry: LedgerEntry
) -> tuple[bool, int | None]:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        result = await uow.ledger.post(entry)
        await uow.commit()
    return result.applied, result.entry.balance_after.tiyin if result.entry.balance_after else None


async def balance_of(factory: async_sessionmaker[AsyncSession], user_id: UserId) -> int:
    async with SqlAlchemyUnitOfWork(factory) as uow:
        return (await uow.ledger.balance(user_id)).amount.tiyin


async def test_new_user_starts_with_zero_balance(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id is not None
    assert await balance_of(session_factory, user.id) == 0


async def test_credit_then_debit_tracks_balance_after(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    assert await post(session_factory, bonus(user.id, 1000, "referral:1")) == (True, 1000)
    assert await post(session_factory, purchase(user.id, 300, "bot_purchase:1")) == (True, 700)
    assert await balance_of(session_factory, user.id) == 700

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        history = await uow.ledger.history(user.id)
    assert [e.amount for e in history] == [-300, 1000]  # newest first
    assert [e.balance_after for e in history] == [Money(700), Money(1000)]


async def test_overdraft_is_rejected_and_nothing_is_written(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    await post(session_factory, bonus(user.id, 100, "referral:1"))
    with pytest.raises(InsufficientFundsError):
        await post(session_factory, purchase(user.id, 101, "bot_purchase:1"))
    assert await balance_of(session_factory, user.id) == 100
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert len(await uow.ledger.history(user.id)) == 1


async def test_reposting_same_key_is_a_noop(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    assert await post(session_factory, bonus(user.id, 500, "referral:7")) == (True, 500)
    assert await post(session_factory, bonus(user.id, 500, "referral:7")) == (False, 500)
    assert await balance_of(session_factory, user.id) == 500


async def test_reusing_key_for_a_different_movement_is_a_bug(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    await post(session_factory, bonus(user.id, 500, "referral:7"))
    with pytest.raises(ValueError, match="reused"):
        await post(session_factory, bonus(user.id, 600, "referral:7"))


async def test_concurrent_debits_never_overdraw(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    """10 parallel purchases of 30 against a balance of 100: exactly 3 may succeed."""
    user = await make_user()
    assert user.id
    uid = user.id
    await post(session_factory, bonus(uid, 100, "referral:seed"))

    async def attempt(i: int) -> bool:
        try:
            await post(session_factory, purchase(uid, 30, f"bot_purchase:{i}"))
        except InsufficientFundsError:
            return False
        return True

    results = await asyncio.gather(*(attempt(i) for i in range(10)))
    assert sum(results) == 3
    assert await balance_of(session_factory, uid) == 10


async def test_concurrent_duplicate_posts_apply_exactly_once(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    """Simulates a payment webhook delivered many times at once."""
    user = await make_user()
    assert user.id
    uid = user.id
    results = await asyncio.gather(
        *(post(session_factory, bonus(uid, 250, "referral:dup")) for _ in range(10))
    )
    assert sum(applied for applied, _ in results) == 1
    assert await balance_of(session_factory, uid) == 250


async def test_ledger_is_append_only(
    engine: AsyncEngine,
    session_factory: async_sessionmaker[AsyncSession],
    make_user: Callable[..., Awaitable[User]],
) -> None:
    user = await make_user()
    assert user.id
    await post(session_factory, bonus(user.id, 100, "referral:1"))
    for stmt in ("UPDATE transactions SET amount = 1000000", "DELETE FROM transactions"):
        async with engine.begin() as conn:
            with pytest.raises(DBAPIError, match="append-only"):
                await conn.execute(text(stmt))


async def test_balance_check_constraint_is_a_backstop(
    engine: AsyncEngine, make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    async with engine.begin() as conn:
        with pytest.raises(DBAPIError, match="ck_balances_amount_non_negative"):
            await conn.execute(
                text("UPDATE balances SET amount = -1 WHERE user_id = :u"), {"u": user.id}
            )


async def test_deposit_credit_is_atomic_with_status_change(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    deposit = Deposit.create(
        user_id=user.id,
        provider=PaymentProvider.CHECKOUT,
        amount=Money(50_000),
        now=NOW,
        ttl=timedelta(minutes=15),
    )
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.deposits.add(deposit)
        await uow.commit()

    # Settle, but crash before commit: neither the status change nor the credit may persist.
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        locked = await uow.deposits.get(deposit.id, for_update=True)
        assert locked
        locked.mark_succeeded(paid_amount=Money(50_000), now=NOW, external_id="inv-1")
        await uow.deposits.save(locked)
        await uow.ledger.post(
            LedgerEntry.credit(
                user_id=user.id,
                amount=locked.amount,
                kind=EntryKind.DEPOSIT,
                key=locked.idempotency_key,
                deposit_id=locked.id,
            )
        )
        # no commit

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        reloaded = await uow.deposits.get(deposit.id)
        assert reloaded
        assert reloaded.status.value == "pending"
        assert (await uow.ledger.balance(user.id)).amount == Money(0)
