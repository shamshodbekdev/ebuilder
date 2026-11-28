"""Shared fixtures for template conversation tests."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from aiogram.fsm.storage.memory import MemoryStorage
from dishka import Provider, Scope, provide

from ebuilder.application.bots.resolve_tenant import TenantBot
from ebuilder.application.ports.clock import Clock
from ebuilder.application.ports.uow import UnitOfWork
from ebuilder.di import TenantsProvider, build_container
from ebuilder.domain.bots.entities import BotId
from ebuilder.presentation.telegram.setup import build_tenant_dispatchers
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork
from tests.telegram_harness import Conversation, recording_bot

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Callable

    from aiogram import Router

    from ebuilder.config import Settings

OWNER_ID = 1000


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def tenant() -> TenantBot:
    return TenantBot(
        bot_id=BotId(uuid4()),
        webhook_id="w" * 24,
        template_code="test",
        telegram_bot_id=555000,
        username="cool_tenant_bot",
        owner_telegram_id=OWNER_ID,
        token="555000:" + "X" * 35,
    )


@pytest.fixture
def open_chat(
    settings: Settings, db: FakeDatabase, clock: FakeClock, tenant: TenantBot
) -> Callable[..., AsyncIterator[Conversation]]:
    """Factory: a conversation with a tenant bot built from ``make_router``."""

    class Fakes(Provider):
        @provide(scope=Scope.REQUEST)
        def uow(self) -> UnitOfWork:
            return FakeUnitOfWork(db)

        @provide(scope=Scope.APP)
        def the_clock(self) -> Clock:
            return clock

    async def _open(
        make_router: Callable[[], Router], *extra: Provider
    ) -> AsyncIterator[Conversation]:
        """``extra`` providers come last, so they may override earlier bindings."""
        container = build_container(settings, Fakes(), TenantsProvider(), *extra)
        dispatcher = build_tenant_dispatchers(container, MemoryStorage(), {"t": make_router})["t"]
        yield Conversation(dispatcher, recording_bot(tenant.token), context={"tenant": tenant})
        await container.close()

    return _open
