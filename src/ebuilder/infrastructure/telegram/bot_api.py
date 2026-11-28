"""Minimal Telegram Bot API client for platform operations (getMe, webhooks, notifications).

This is deliberately separate from aiogram, which handles *conversations*. These calls run
for many different tokens, so a shared ``httpx.AsyncClient`` beats creating an aiogram ``Bot``
(and its session) per token.

The token is part of the request URL, so it is format-checked before any request is made. A
value like ``123:abc/../../`` must never be able to change the request path.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

import httpx
import structlog

from ebuilder.application.ports.telegram import (
    BotIdentity,
    InvalidBotTokenError,
    RecipientUnavailableError,
    TelegramApiError,
)

if TYPE_CHECKING:
    from collections.abc import Sequence

log = structlog.get_logger(__name__)

TOKEN_PATTERN = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,64}$")
_TOKEN_REJECTED = {401, 404}  # Unauthorized / no such token
# 403 concerns the chat, not the token: "bot was blocked by the user", "user is deactivated".
_RECIPIENT_REFUSED = 403
_CHAT_GONE = ("chat not found", "user not found")


class TelegramHttpBotApi:
    """Implements the ``TelegramBotApi`` port."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        base_url: str = "https://api.telegram.org",
        timeout_seconds: float = 10.0,
    ) -> None:
        self._http = http
        self._base = base_url.rstrip("/")
        self._timeout = timeout_seconds

    async def get_me(self, token: str) -> BotIdentity:
        result = await self._call(token, "getMe", {})
        if not isinstance(result, dict) or not result.get("is_bot"):
            raise InvalidBotTokenError("token does not belong to a bot")
        try:
            return BotIdentity(
                id=int(result["id"]),
                username=str(result["username"]),
                first_name=str(result.get("first_name", "")),
            )
        except (KeyError, TypeError, ValueError) as exc:
            raise TelegramApiError("getMe returned an unexpected payload") from exc

    async def set_webhook(
        self, token: str, *, url: str, secret_token: str, allowed_updates: Sequence[str]
    ) -> None:
        await self._call(
            token,
            "setWebhook",
            {
                "url": url,
                "secret_token": secret_token,
                "allowed_updates": list(allowed_updates),
                "drop_pending_updates": True,
                "max_connections": 40,
            },
        )

    async def delete_webhook(self, token: str, *, drop_pending_updates: bool = False) -> None:
        await self._call(token, "deleteWebhook", {"drop_pending_updates": drop_pending_updates})

    async def send_message(self, token: str, chat_id: int, text: str) -> None:
        await self._call(
            token,
            "sendMessage",
            {
                "chat_id": chat_id,
                "text": text,
                "parse_mode": "HTML",
                "link_preview_options": {"is_disabled": True},
            },
        )

    async def _call(self, token: str, method: str, payload: dict[str, Any]) -> Any:
        if not TOKEN_PATTERN.match(token):
            raise InvalidBotTokenError("malformed bot token")
        try:
            response = await self._http.post(
                f"{self._base}/bot{token}/{method}", json=payload, timeout=self._timeout
            )
        except httpx.HTTPError as exc:
            # Never include the exception text: httpx messages can contain the URL (token).
            log.warning("telegram.transport_error", method=method, error=type(exc).__name__)
            raise TelegramApiError(f"{method}: transport error") from None

        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code in _TOKEN_REJECTED:
            raise InvalidBotTokenError("Telegram rejected the token")
        if not isinstance(body, dict) or body.get("ok") is not True:
            description = str(body.get("description", "")) if isinstance(body, dict) else ""
            if response.status_code == _RECIPIENT_REFUSED or (
                response.status_code == 400 and any(m in description.lower() for m in _CHAT_GONE)
            ):
                log.info("telegram.recipient_unavailable", method=method)
                raise RecipientUnavailableError(f"{method}: {description[:200]}")
            params = body.get("parameters") if isinstance(body, dict) else None
            retry_after = params.get("retry_after") if isinstance(params, dict) else None
            log.warning(
                "telegram.api_error",
                method=method,
                status=response.status_code,
                description=description[:200],
            )
            raise TelegramApiError(
                f"{method}: {response.status_code} {description[:200]}",
                retry_after=int(retry_after) if isinstance(retry_after, int) else None,
            )
        return body.get("result")
