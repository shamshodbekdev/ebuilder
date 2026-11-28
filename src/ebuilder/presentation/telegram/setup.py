"""Construction of the Aiogram side of the API process."""

from __future__ import annotations

from typing import TYPE_CHECKING

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.client.session.aiohttp import AiohttpSession
from aiogram.enums import ParseMode
from aiogram.fsm.storage.base import BaseStorage
from dishka.integrations.aiogram import inject, inject_router, setup_dishka

from ebuilder.config import Settings
from ebuilder.presentation.telegram.platform.router import build_platform_router
from ebuilder.presentation.telegram.platform.runtime import PlatformBot
from ebuilder.presentation.telegram.templates.registry import TEMPLATE_ROUTERS
from ebuilder.presentation.telegram.tenant_runtime import TenantRuntime

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping

    from aiogram import Router
    from dishka import AsyncContainer


def attach_container(dispatcher: Dispatcher, container: AsyncContainer) -> None:
    """Connect Dishka to a dispatcher that is fed via webhooks.

    ``setup_dishka(auto_inject=True)`` defers handler injection to the dispatcher's *startup*
    event, which never fires when updates are fed directly from a webhook. Without injecting
    explicitly, every handler with a ``FromDishka`` parameter would fail at runtime.
    """
    setup_dishka(container=container, router=dispatcher)
    inject_router(router=dispatcher, inject_func=inject)


def build_tenant_dispatchers(
    container: AsyncContainer,
    storage: BaseStorage,
    routers: Mapping[str, Callable[[], Router]],
) -> dict[str, Dispatcher]:
    """One Dispatcher per template. They share the FSM storage, which is keyed by bot id."""
    dispatchers: dict[str, Dispatcher] = {}
    for code, make_router in routers.items():
        dispatcher = Dispatcher(storage=storage, name=f"tenant:{code}")
        dispatcher.include_router(make_router())
        attach_container(dispatcher, container)
        dispatchers[code] = dispatcher
    return dispatchers


async def build_tenant_runtime(
    container: AsyncContainer, routers: Mapping[str, Callable[[], Router]] | None = None
) -> TenantRuntime:
    storage = await container.get(BaseStorage)
    dispatchers = build_tenant_dispatchers(container, storage, routers or TEMPLATE_ROUTERS)
    return TenantRuntime(dispatchers, AiohttpSession())


async def build_platform_bot(container: AsyncContainer) -> PlatformBot:
    settings = await container.get(Settings)
    storage = await container.get(BaseStorage)
    token = settings.telegram.platform_bot_token.get_secret_value()
    bot = Bot(
        token,
        session=AiohttpSession(),
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dispatcher = Dispatcher(storage=storage, name="platform")
    dispatcher.include_router(build_platform_router())
    attach_container(dispatcher, container)
    return PlatformBot(
        dispatcher,
        bot,
        secret=settings.telegram.platform_webhook_secret.get_secret_value(),
        token=token,
    )
