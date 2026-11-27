"""Webhook identity for tenant bots.

Each bot gets a random, opaque ``webhook_id`` that is used as its URL path segment, never its
token (ANALYSIS.md §3.1, item 5). The ``secret_token`` Telegram must echo in
``X-Telegram-Bot-Api-Secret-Token`` is derived as HMAC(key, webhook_id), so no per-bot secret
has to be stored and a database dump alone does not reveal it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

WEBHOOK_PATH_PREFIX = "/webhook"
_WEBHOOK_ID_BYTES = 18  # 24 urlsafe chars, 144 bits


def new_webhook_id() -> str:
    return secrets.token_urlsafe(_WEBHOOK_ID_BYTES)


class BotWebhooks:
    def __init__(self, public_url: str, key: bytes) -> None:
        if len(key) < 32:
            raise ValueError("webhook key must be at least 32 bytes")
        self._base = public_url.rstrip("/")
        self._key = key

    def url(self, webhook_id: str) -> str:
        return f"{self._base}{WEBHOOK_PATH_PREFIX}/{webhook_id}"

    def secret(self, webhook_id: str) -> str:
        """Value for ``secret_token``: Telegram allows 1-256 chars of [A-Za-z0-9_-]."""
        digest = hmac.new(self._key, f"tenant:{webhook_id}".encode(), hashlib.sha256).digest()
        return base64.urlsafe_b64encode(digest).rstrip(b"=").decode()

    def verify(self, webhook_id: str, presented: str | None) -> bool:
        return presented is not None and hmac.compare_digest(self.secret(webhook_id), presented)
