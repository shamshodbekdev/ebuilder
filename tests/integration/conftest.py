"""Integration fixtures: a real PostgreSQL, migrated with the production Alembic scripts.

Set ``TEST_DATABASE_URL`` (``postgresql+asyncpg://...``) to run these tests; ``make
test-integration`` starts a disposable PostgreSQL container and sets it. Without the variable the
tests are skipped, so ``make test`` stays fast and dependency-free.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING

import pytest
from alembic import command
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from ebuilder.domain.users.entities import TelegramUserId, User
from ebuilder.entrypoints.migrate import alembic_config
from ebuilder.infrastructure.db.engine import create_session_factory
from ebuilder.infrastructure.db.uow import SqlAlchemyUnitOfWork

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from alembic.config import Config
    from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

DATABASE_URL = os.environ.get("TEST_DATABASE_URL")

pytestmark = pytest.mark.integration


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    if DATABASE_URL:
        return
    skip = pytest.mark.skip(reason="TEST_DATABASE_URL not set (run `make test-integration`)")
    for item in items:
        if "integration" in item.keywords:
            item.add_marker(skip)


@pytest.fixture(scope="session")
def alembic_cfg() -> Config:
    cfg = alembic_config()
    cfg.attributes["database_url"] = DATABASE_URL
    return cfg


@pytest.fixture(scope="session")
def migrated(alembic_cfg: Config) -> None:
    """Rebuild the schema from scratch once per session through the real migrations."""
    if not DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")


@pytest.fixture
async def engine(migrated: None) -> AsyncIterator[AsyncEngine]:
    assert DATABASE_URL
    engine = create_async_engine(DATABASE_URL, pool_size=20)
    async with engine.begin() as conn:
        # TRUNCATE is not a row-level UPDATE/DELETE, so the append-only trigger allows it.
        await conn.execute(
            text(
                "TRUNCATE notifications, movie_purchases, movie_access_codes, movies, "
                "tenant_payment_accounts, feedback_messages, tenant_members, transactions, "
                "deposits, bots, balances, users RESTART IDENTITY CASCADE"
            )
        )
    yield engine
    await engine.dispose()


@pytest.fixture
def session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return create_session_factory(engine)


@pytest.fixture
def uow(session_factory: async_sessionmaker[AsyncSession]) -> SqlAlchemyUnitOfWork:
    return SqlAlchemyUnitOfWork(session_factory)


@pytest.fixture
def make_user(
    session_factory: async_sessionmaker[AsyncSession],
) -> Callable[..., Awaitable[User]]:
    """Persist a user in its own committed transaction."""
    counter = iter(range(1, 1_000_000))

    async def _make(telegram_id: int | None = None) -> User:
        async with SqlAlchemyUnitOfWork(session_factory) as uow:
            user = await uow.users.add(
                User(telegram_id=TelegramUserId(telegram_id or next(counter)), first_name="T")
            )
            await uow.commit()
        return user

    return _make
