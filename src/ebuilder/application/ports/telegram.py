"""Port for the parts of the Telegram Bot API that platform logic needs (not message handling)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

from ebuilder.domain.shared.errors import DomainError

if TYPE_CHECKING:
    from collections.abc import Sequence


class InvalidBotTokenError(DomainError):
    """The token is malformed, revoked, or does not belong to a bot."""

    code = "invalid_bot_token"


class TelegramApiError(Exception):
    """Telegram was unreachable or refused the call for a reason other than the token."""

    def __init__(self, message: str, *, retry_after: int | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RecipientUnavailableError(TelegramApiError):
    """The chat cannot receive messages from this bot (it was blocked, or the account was
    deleted). Unlike other API errors, retrying will not help."""


@dataclass(frozen=True, slots=True)
class BotIdentity:
    id: int
    username: str
    first_name: str


class TelegramBotApi(Protocol):
    async def get_me(self, token: str) -> BotIdentity:
        """Validate a token by asking Telegram who it belongs to."""
        ...

    async def set_webhook(
        self, token: str, *, url: str, secret_token: str, allowed_updates: Sequence[str]
    ) -> None: ...

    async def delete_webhook(self, token: str, *, drop_pending_updates: bool = False) -> None: ...

    async def send_message(self, token: str, chat_id: int, text: str) -> None:
        """Send an HTML message from any bot (notifications outside a conversation).

        Raises ``RecipientUnavailableError`` if the user blocked the bot or is gone, and
        ``TelegramApiError`` for other refusals or outages.
        """
        ...
