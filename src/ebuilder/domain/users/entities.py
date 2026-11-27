"""Platform users: the people who create and pay for bots."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, NewType

from ebuilder.domain.shared.errors import DomainError, ValidationError

if TYPE_CHECKING:
    from datetime import datetime

UserId = NewType("UserId", int)
TelegramUserId = NewType("TelegramUserId", int)

SUPPORTED_LANGUAGES = frozenset({"uz", "ru", "en"})
DEFAULT_LANGUAGE = "uz"


class UserBannedError(DomainError):
    code = "user_banned"


@dataclass(slots=True, kw_only=True)
class User:
    """A Telegram account registered on the platform.

    ``id`` is our own surrogate key (``None`` until persisted); ``telegram_id`` is the stable
    external identity and is unique.
    """

    telegram_id: TelegramUserId
    first_name: str
    username: str | None = None
    language: str = DEFAULT_LANGUAGE
    is_banned: bool = False
    referrer_id: UserId | None = None
    id: UserId | None = None
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.telegram_id <= 0:
            raise ValidationError("telegram_id must be positive")
        if self.language not in SUPPORTED_LANGUAGES:
            self.language = DEFAULT_LANGUAGE

    def ensure_active(self) -> None:
        if self.is_banned:
            raise UserBannedError

    def ban(self) -> None:
        self.is_banned = True

    def unban(self) -> None:
        self.is_banned = False

    def update_profile(self, *, first_name: str, username: str | None) -> bool:
        """Sync Telegram profile data; returns whether anything changed."""
        changed = (self.first_name, self.username) != (first_name, username)
        self.first_name, self.username = first_name, username
        return changed
