from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

if TYPE_CHECKING:
    from ebuilder.config import DatabaseSettings


def create_engine(settings: DatabaseSettings) -> AsyncEngine:
    return create_async_engine(
        settings.url,
        pool_size=settings.pool_size,
        max_overflow=settings.pool_size,
        pool_pre_ping=True,  # survive PostgreSQL restarts without failing the first request
        pool_recycle=1800,
        echo=settings.echo,
        connect_args={
            # Fail fast instead of letting a stuck query or lock hold a webhook request.
            "server_settings": {
                "statement_timeout": "15000",
                "lock_timeout": "5000",
                "idle_in_transaction_session_timeout": "30000",
                "application_name": "ebuilder",
            },
            "timeout": 10,
        },
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: repositories map rows to entities before commit, and lazy
    # reloads after commit would issue surprise queries.
    return async_sessionmaker(engine, expire_on_commit=False, autoflush=False)
