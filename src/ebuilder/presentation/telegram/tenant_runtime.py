"""Multi-tenant update processing: one shared runtime serves every tenant bot.

Competitors copied a PHP file per bot. Here a bot is a database row: an update for webhook id
``W`` is routed to the Aiogram dispatcher of ``W``'s template, with an ``aiogram.Bot`` built
from the decrypted token. All bots share one HTTP session, and every template's dispatcher
shares one FSM storage keyed by bot id.

Lookups are cached for a short TTL (positive and negative), so a busy bot costs one DB query per
minute instead of one per update. Status changes (suspension, deletion) take effect within
that TTL.
"""

from __future__ import annotations

import time
from collections import OrderedDict
from dataclasses import dataclass
from enum import StrEnum
from typing import TYPE_CHECKING, Any

import structlog
from aiogram import Bot
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.types import Update
from pydantic import ValidationError

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable, Mapping

    from aiogram import Dispatcher
    from aiogram.client.session.base import BaseSession

    from ebuilder.application.bots.resolve_tenant import TenantBot

log = structlog.get_logger(__name__)


class TenantOutcome(StrEnum):
    PROCESSED = "processed"
    IGNORED = "ignored"  # unknown, inactive or unpaid bot
    NO_TEMPLATE = "no_template"  # template code without a registered implementation
    INVALID_UPDATE = "invalid_update"
    HANDLER_ERROR = "handler_error"


@dataclass(slots=True)
class _Entry:
    tenant: TenantBot | None
    bot: Bot | None
    expires: float


class TenantRuntime:
    def __init__(
        self,
        dispatchers: Mapping[str, Dispatcher],
        session: BaseSession,
        *,
        cache_ttl_seconds: float = 60.0,
        max_cached_bots: int = 5_000,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._dispatchers = dispatchers
        self._session = session
        self._ttl = cache_ttl_seconds
        self._max = max_cached_bots
        self._clock = clock
        self._cache: OrderedDict[str, _Entry] = OrderedDict()

    @property
    def template_codes(self) -> frozenset[str]:
        return frozenset(self._dispatchers)

    async def handle(
        self,
        webhook_id: str,
        payload: dict[str, Any],
        resolve: Callable[[str], Awaitable[TenantBot | None]],
    ) -> TenantOutcome:
        entry = await self._lookup(webhook_id, resolve)
        if entry.tenant is None or entry.bot is None:
            return TenantOutcome.IGNORED
        dispatcher = self._dispatchers.get(entry.tenant.template_code)
        bound = log.bind(bot_id=str(entry.tenant.bot_id), template=entry.tenant.template_code)
        if dispatcher is None:
            bound.error("tenant.template_not_registered")
            return TenantOutcome.NO_TEMPLATE
        try:
            update = Update.model_validate(payload, context={"bot": entry.bot})
        except ValidationError:
            bound.warning("tenant.invalid_update")
            return TenantOutcome.INVALID_UPDATE
        try:
            await dispatcher.feed_update(entry.bot, update, tenant=entry.tenant)
        except Exception:
            # Answer 200 anyway: Telegram would otherwise retry the same update and hit the
            # same bug repeatedly. The traceback is logged for us to fix.
            bound.exception("tenant.handler_failed", update_id=update.update_id)
            return TenantOutcome.HANDLER_ERROR
        return TenantOutcome.PROCESSED

    async def close(self) -> None:
        await self._session.close()

    def invalidate(self, webhook_id: str) -> None:
        """Drop a cached lookup, e.g. right after a bot was suspended or its token rotated."""
        self._cache.pop(webhook_id, None)

    async def _lookup(
        self, webhook_id: str, resolve: Callable[[str], Awaitable[TenantBot | None]]
    ) -> _Entry:
        now = self._clock()
        cached = self._cache.get(webhook_id)
        if cached is not None and cached.expires > now:
            self._cache.move_to_end(webhook_id)
            return cached

        tenant = await resolve(webhook_id)
        bot = self._bot_for(tenant, cached) if tenant is not None else None
        entry = _Entry(tenant=tenant, bot=bot, expires=now + self._ttl)
        self._cache[webhook_id] = entry
        self._cache.move_to_end(webhook_id)
        while len(self._cache) > self._max:
            self._cache.popitem(last=False)
        return entry

    def _bot_for(self, tenant: TenantBot, cached: _Entry | None) -> Bot:
        # Reuse the Bot object while the token is unchanged, to keep aiogram's own caches.
        if (
            cached is not None
            and cached.bot is not None
            and cached.tenant is not None
            and cached.tenant.token == tenant.token
        ):
            return cached.bot
        return Bot(
            tenant.token,
            session=self._session,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
