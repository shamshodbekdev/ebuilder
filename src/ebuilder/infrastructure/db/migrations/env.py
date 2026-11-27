"""Alembic environment (async engine).

The database URL is never read from alembic.ini. It comes from ``Settings`` (see
``ebuilder.entrypoints.migrate``), so migrations use exactly the same configuration as the app.
"""

from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from alembic import context
from sqlalchemy.ext.asyncio import create_async_engine

from ebuilder.config import Settings
from ebuilder.infrastructure.db.models import Base

if TYPE_CHECKING:
    from sqlalchemy.engine import URL, Connection

config = context.config
target_metadata = Base.metadata


def _url() -> URL | str:
    override = config.attributes.get("database_url")
    if override is not None:
        return override  # type: ignore[no-any-return]
    return Settings().db.url


def _configure(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        compare_type=True,
        compare_server_default=True,
    )
    with context.begin_transaction():
        context.run_migrations()


async def _run_online() -> None:
    engine = create_async_engine(_url())
    async with engine.connect() as connection:
        await connection.run_sync(_configure)
    await engine.dispose()


if context.is_offline_mode():
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    asyncio.run(_run_online())
