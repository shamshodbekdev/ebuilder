"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import structlog
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ebuilder import __version__
from ebuilder.config import Environment, Settings
from ebuilder.presentation.api.middleware import RequestContextMiddleware
from ebuilder.presentation.api.routes import health, payments

if TYPE_CHECKING:
    from collections.abc import AsyncIterator

    from dishka import AsyncContainer

log = structlog.get_logger(__name__)


def create_app(container: AsyncContainer, settings: Settings) -> FastAPI:
    """Build the HTTP application.

    The container is created by the caller (entrypoint or test), so the app never reads global
    state and tests can inject fakes.
    """

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        log.info("api.startup", env=settings.app.env, version=__version__)
        yield
        await container.close()
        log.info("api.shutdown")

    is_prod = settings.app.env is Environment.PRODUCTION
    app = FastAPI(
        title="eBuilder API",
        version=__version__,
        lifespan=lifespan,
        # Interactive docs expose the attack surface; keep them off in production.
        docs_url=None if is_prod else "/docs",
        redoc_url=None,
        openapi_url=None if is_prod else "/openapi.json",
    )
    app.add_middleware(RequestContextMiddleware)
    app.add_exception_handler(Exception, _unhandled_exception)
    app.include_router(health.router)
    if settings.checkout is not None:
        app.include_router(payments.router)
    setup_dishka(container, app)
    return app


async def _unhandled_exception(_: Request, exc: Exception) -> JSONResponse:
    # Log the full traceback server-side; never leak internals to the client.
    log.exception("api.unhandled_exception", exc_type=type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "internal_error"})
