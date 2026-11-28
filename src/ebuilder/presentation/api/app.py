"""FastAPI application factory."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import structlog
from dishka.integrations.fastapi import setup_dishka
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from ebuilder import __version__
from ebuilder.application.ports.telegram import TelegramBotApi
from ebuilder.config import Environment, Settings
from ebuilder.presentation.api.middleware import RequestContextMiddleware
from ebuilder.presentation.api.routes import (
    health,
    movie_payments,
    payments,
    platform_webhook,
    telegram_webhook,
)

if TYPE_CHECKING:
    from collections.abc import AsyncIterator, Awaitable, Callable

    from dishka import AsyncContainer

    from ebuilder.presentation.telegram.platform.runtime import PlatformBot
    from ebuilder.presentation.telegram.tenant_runtime import TenantRuntime

    RuntimeFactory = Callable[[AsyncContainer], Awaitable[TenantRuntime]]
    PlatformFactory = Callable[[AsyncContainer], Awaitable[PlatformBot]]

log = structlog.get_logger(__name__)


def create_app(
    container: AsyncContainer,
    settings: Settings,
    *,
    tenant_runtime_factory: RuntimeFactory | None = None,
    platform_bot_factory: PlatformFactory | None = None,
) -> FastAPI:
    """Build the HTTP application.

    The container and runtime factory come from the caller (entrypoint or test), so the app
    never reads global state and tests can inject fakes.
    """

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        log.info("api.startup", env=settings.app.env, version=__version__)
        runtime = await tenant_runtime_factory(container) if tenant_runtime_factory else None
        platform = await platform_bot_factory(container) if platform_bot_factory else None
        app.state.tenant_runtime = runtime
        app.state.platform_bot = platform
        if platform is not None and settings.app.env is Environment.PRODUCTION:
            await platform.register_webhook(
                await container.get(TelegramBotApi), str(settings.app.public_url)
            )
        try:
            yield
        finally:
            if platform is not None:
                await platform.close()
            if runtime is not None:
                await runtime.close()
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
    app.include_router(platform_webhook.router)  # before the tenant catch-all route
    app.include_router(telegram_webhook.router)
    # Movie purchases are paid into owners' own shops: always routed, with or without ours.
    app.include_router(movie_payments.router)
    if settings.checkout is not None:
        app.include_router(payments.router)
    setup_dishka(container, app)
    return app


async def _unhandled_exception(_: Request, exc: Exception) -> JSONResponse:
    # Log the full traceback server-side; never leak internals to the client.
    log.exception("api.unhandled_exception", exc_type=type(exc).__name__)
    return JSONResponse(status_code=500, content={"detail": "internal_error"})
