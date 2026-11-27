"""HTTP API process: Telegram webhooks, payment webhooks and health checks."""

from __future__ import annotations

from typing import TYPE_CHECKING

import uvicorn

from ebuilder.config import LogFormat, Settings
from ebuilder.di import build_container
from ebuilder.infrastructure.observability.logging import configure_logging
from ebuilder.presentation.api.app import create_app
from ebuilder.presentation.telegram.setup import build_platform_bot, build_tenant_runtime

if TYPE_CHECKING:
    from fastapi import FastAPI


def build_app() -> FastAPI:
    """Uvicorn factory (``uvicorn --factory ebuilder.entrypoints.api:build_app``)."""
    settings = Settings()  # values come from the environment / .env
    configure_logging(
        level=settings.app.log_level,
        json=settings.app.log_format is LogFormat.JSON,
    )
    return create_app(
        build_container(settings),
        settings,
        tenant_runtime_factory=build_tenant_runtime,
        platform_bot_factory=build_platform_bot,
    )


def run() -> None:
    uvicorn.run(
        "ebuilder.entrypoints.api:build_app",
        factory=True,
        host="0.0.0.0",  # noqa: S104  # bound inside the container; Nginx is the public edge
        port=8000,
        proxy_headers=True,
        forwarded_allow_ips="*",
        log_config=None,  # logging is configured by configure_logging()
        access_log=False,  # RequestContextMiddleware emits structured access logs
    )
