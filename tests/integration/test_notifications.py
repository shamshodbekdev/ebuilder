"""Notification outbox against real PostgreSQL: deduplication, claiming and delivery races."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import DBAPIError

from ebuilder.application.notifications.deliver import DeliverNotifications
from ebuilder.application.payments.confirm_checkout_deposit import ConfirmCheckoutDeposit
from ebuilder.application.payments.create_checkout_deposit import (
    CreateCheckoutDeposit,
    CreateCheckoutDepositCommand,
)
from ebuilder.application.payments.webhook_urls import CheckoutWebhookUrls, WebhookTokenSigner
from ebuilder.application.ports.payments import ProviderPaymentStatus
from ebuilder.domain.billing.entities import Deposit, DepositId, DepositStatus, PaymentProvider
from ebuilder.domain.notifications.entities import Notification, NotificationStatus
from ebuilder.domain.shared.money import Money
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.models import NotificationModel
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork
from ebuilder.presentation.telegram.platform.notifications import PlatformNotificationRenderer
from tests.fakes import FakeCheckoutGateway, FakeClock, FakeTelegramApi

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable

    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

    from ebuilder.domain.users.entities import User

pytestmark = pytest.mark.integration

T0 = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def credited(user: User, *, at: datetime = T0) -> Notification:
    assert user.id
    deposit = Deposit(
        id=DepositId(uuid4()),
        user_id=user.id,
        provider=PaymentProvider.CHECKOUT,
        amount=Money.from_uzs(10_000),
        status=DepositStatus.SUCCEEDED,
        created_at=at,
        expires_at=at + timedelta(hours=1),
        paid_at=at,
    )
    return Notification.deposit_credited(deposit, at)


async def rows(factory: async_sessionmaker[AsyncSession]) -> list[NotificationModel]:
    async with factory() as session:
        return list(await session.scalars(select(NotificationModel).order_by(NotificationModel.id)))


async def test_add_is_deduplicated_and_round_trips(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    n = credited(user)
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.notifications.add(n)
        assert n.id is not None
        assert n.created_at is not None
        again = credited(user)
        again.dedupe_key = n.dedupe_key
        assert not await uow.notifications.add(again)
        await uow.commit()

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        claimed = await uow.notifications.claim_next(T0)
        assert claimed == n
        claimed.retry_later(T0, "telegram_error")
        await uow.notifications.save(claimed)
        await uow.commit()

    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        assert await uow.notifications.claim_next(T0) is None  # not due yet
        later = await uow.notifications.claim_next(T0 + timedelta(minutes=1))
        assert later is not None
        assert (later.attempts, later.last_error) == (1, "telegram_error")
        later.mark_sent(T0 + timedelta(minutes=1))
        await uow.notifications.save(later)
        await uow.commit()

    [row] = await rows(session_factory)
    assert (row.status, row.attempts, row.payload) == (
        "sent",
        2,
        {"amount": 1_000_000, "provider": "checkout"},
    )


async def test_status_and_sent_time_agree(
    engine: AsyncEngine, make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    async with engine.begin() as conn:
        with pytest.raises(DBAPIError, match="ck_notifications_sent_iff_sent_at"):
            await conn.execute(
                text(
                    "INSERT INTO notifications (user_id, kind, dedupe_key, payload, status, "
                    "next_attempt_at) VALUES (:u, 'deposit_credited', 'k', '{}', 'sent', now())"
                ),
                {"u": user.id},
            )


async def test_claimed_rows_are_skipped_not_waited_for(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    first, second = credited(await make_user()), credited(await make_user(), at=T0 + timedelta(1))
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        await uow.notifications.add(first)
        await uow.notifications.add(second)
        await uow.commit()

    now = T0 + timedelta(days=2)
    async with SqlAlchemyUnitOfWork(session_factory) as holder:
        held = await holder.notifications.claim_next(now)
        assert held is not None
        assert held.id == first.id
        async with SqlAlchemyUnitOfWork(session_factory) as other:
            # Would block until timeout without SKIP LOCKED.
            got = await asyncio.wait_for(other.notifications.claim_next(now), timeout=5)
            assert got is not None
            assert got.id == second.id


async def test_concurrent_dispatchers_send_each_message_once(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    users = [await make_user() for _ in range(12)]
    async with SqlAlchemyUnitOfWork(session_factory) as uow:
        for i, user in enumerate(users):
            await uow.notifications.add(credited(user, at=T0 + timedelta(seconds=i)))
        await uow.commit()
    telegram, clock = FakeTelegramApi(), FakeClock(T0 + timedelta(minutes=1))

    async def no_sleep(_: float) -> None:
        await asyncio.sleep(0)

    def dispatcher() -> DeliverNotifications:
        return DeliverNotifications(
            SqlAlchemyUnitOfWork(session_factory),
            telegram,
            PlatformNotificationRenderer(),
            clock,
            token="1:t",
            sleep=no_sleep,
        )

    reports = await asyncio.gather(*(dispatcher()() for _ in range(4)))

    assert sum(r.sent for r in reports) == 12
    assert sorted(chat for _, chat, _ in telegram.sent) == sorted(u.telegram_id for u in users)
    assert {r.status for r in await rows(session_factory)} == {NotificationStatus.SENT.value}


async def test_concurrent_webhooks_record_one_notification(
    session_factory: async_sessionmaker[AsyncSession], make_user: Callable[..., Awaitable[User]]
) -> None:
    user = await make_user()
    assert user.id
    gateway, clock = FakeCheckoutGateway(), SystemClock()
    urls = CheckoutWebhookUrls("https://ebuilder.uz", WebhookTokenSigner(b"s" * 32))
    create = CreateCheckoutDeposit(
        SqlAlchemyUnitOfWork(session_factory), gateway, urls, clock, timedelta(hours=1)
    )
    created = await create(CreateCheckoutDepositCommand(user.id, Money.from_uzs(75_000)))
    gateway.set_status(f"uuid-{created.deposit_id}", ProviderPaymentStatus.PAID)

    await asyncio.gather(
        *(
            ConfirmCheckoutDeposit(SqlAlchemyUnitOfWork(session_factory), gateway, clock)(
                created.deposit_id
            )
            for _ in range(10)
        )
    )

    async with session_factory() as session:
        count = await session.scalar(select(func.count()).select_from(NotificationModel))
    assert count == 1
    [row] = await rows(session_factory)
    assert row.dedupe_key == f"deposit:{created.deposit_id}"
    assert row.user_id == user.id
