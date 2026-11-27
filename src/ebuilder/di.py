"""Dependency-injection composition root.

This is the only module that names concrete infrastructure classes. Each process (API, worker,
HUMO listener) builds its container from the providers it needs, so a process never initialises
resources it does not use.
"""

from __future__ import annotations

from collections.abc import AsyncIterator

from dishka import AsyncContainer, Provider, Scope, from_context, make_async_container, provide
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from ebuilder.application.ports.clock import Clock
from ebuilder.application.ports.uow import UnitOfWork
from ebuilder.config import Settings
from ebuilder.infrastructure.clock import SystemClock
from ebuilder.infrastructure.db.engine import create_engine, create_session_factory
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork


class ConfigProvider(Provider):
    """Exposes the immutable ``Settings`` passed in when the container is created."""

    settings = from_context(provides=Settings, scope=Scope.APP)


class InfrastructureProvider(Provider):
    clock = provide(SystemClock, scope=Scope.APP, provides=Clock)


class DatabaseProvider(Provider):
    @provide(scope=Scope.APP)
    async def engine(self, settings: Settings) -> AsyncIterator[AsyncEngine]:
        engine = create_engine(settings.db)
        yield engine
        await engine.dispose()

    @provide(scope=Scope.APP)
    def session_factory(self, engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
        return create_session_factory(engine)

    @provide(scope=Scope.REQUEST)
    def unit_of_work(self, session_factory: async_sessionmaker[AsyncSession]) -> UnitOfWork:
        return SqlAlchemyUnitOfWork(session_factory)


def default_providers() -> tuple[Provider, ...]:
    return (InfrastructureProvider(), DatabaseProvider())


def build_container(settings: Settings, *providers: Provider) -> AsyncContainer:
    """Create the application container.

    Pass providers explicitly to swap or extend bindings (tests, individual entrypoints);
    with none given, the default production providers are used.
    """
    return make_async_container(
        ConfigProvider(),
        *(providers or default_providers()),
        context={Settings: settings},
    )
