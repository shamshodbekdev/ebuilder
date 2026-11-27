"""The platform bot's webhook processing and registration."""

from __future__ import annotations

import hmac
from typing import TYPE_CHECKING, Any

import structlog
from aiogram.types import Update
from pydantic import ValidationError

from ebuilder.application.ports.telegram import InvalidBotTokenError, TelegramApiError

if TYPE_CHECKING:
    from aiogram import Bot, Dispatcher

    from ebuilder.application.ports.telegram import TelegramBotApi

log = structlog.get_logger(__name__)

PLATFORM_WEBHOOK_PATH = "/webhook/platform"
ALLOWED_UPDATES = ("message", "callback_query")


class PlatformBot:
    def __init__(self, dispatcher: Dispatcher, bot: Bot, *, secret: str, token: str) -> None:
        self._dispatcher = dispatcher
        self._bot = bot
        self._secret = secret
        self._token = token

    def verify(self, presented: str | None) -> bool:
        return presented is not None and hmac.compare_digest(self._secret, presented)

    async def handle(self, payload: dict[str, Any]) -> None:
        try:
            update = Update.model_validate(payload, context={"bot": self._bot})
        except ValidationError:
            log.warning("platform.invalid_update")
            return
        try:
            await self._dispatcher.feed_update(self._bot, update)
        except Exception:
            # 200 anyway: a retry would hit the same bug. The traceback is in the logs.
            log.exception("platform.handler_failed", update_id=update.update_id)

    async def register_webhook(self, api: TelegramBotApi, public_url: str) -> bool:
        """Point the platform bot at this deployment. Failures are logged, never fatal."""
        try:
            await api.set_webhook(
                self._token,
                url=f"{public_url.rstrip('/')}{PLATFORM_WEBHOOK_PATH}",
                secret_token=self._secret,
                allowed_updates=ALLOWED_UPDATES,
            )
        except (InvalidBotTokenError, TelegramApiError) as exc:
            log.error("platform.webhook_registration_failed", error=type(exc).__name__)
            return False
        log.info("platform.webhook_registered")
        return True

    async def close(self) -> None:
        await self._bot.session.close()
