"""Tenant bots: Telegram bots that platform users create from templates."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, NewType
from uuid import UUID

from ebuilder.domain.shared.errors import InvalidStateTransitionError, ValidationError

if TYPE_CHECKING:
    from ebuilder.domain.users.entities import UserId

BotId = NewType("BotId", UUID)

# Telegram rules: 5-32 chars, latin letters, digits and underscores, ending in "bot".
_BOT_USERNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_]{3,30}[Bb][Oo][Tt]$")
_TEMPLATE_CODE = re.compile(r"^[a-z][a-z0-9_]{1,48}$")
_WEBHOOK_ID = re.compile(r"^[A-Za-z0-9_-]{16,64}$")


class BotStatus(StrEnum):
    PENDING = "pending"  # reserved while it is being provisioned; not yet paid or running
    ACTIVE = "active"
    SUSPENDED = "suspended"  # subscription ran out; webhook removed, data kept
    DISABLED = "disabled"  # stopped by the owner
    DELETED = "deleted"  # soft-deleted; telegram_bot_id may be registered again


@dataclass(slots=True, kw_only=True)
class Bot:
    """A tenant bot.

    The token is held only in encrypted form (``token_ciphertext``). ``token_fingerprint`` is a
    short, non-reversible hash used to recognise a token in logs and support requests.
    ``webhook_id`` is the opaque path segment Telegram posts updates to. It is never the token
    (ANALYSIS.md §3.1, item 5).
    """

    id: BotId
    owner_id: UserId
    telegram_bot_id: int
    username: str
    template_code: str
    token_ciphertext: bytes
    token_fingerprint: str
    webhook_id: str
    status: BotStatus
    paid_until: datetime
    created_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.telegram_bot_id <= 0:
            raise ValidationError("telegram_bot_id must be positive")
        if not _BOT_USERNAME.match(self.username):
            raise ValidationError(f"invalid bot username: {self.username!r}")
        if not _TEMPLATE_CODE.match(self.template_code):
            raise ValidationError(f"invalid template code: {self.template_code!r}")
        if not _WEBHOOK_ID.match(self.webhook_id):
            raise ValidationError("invalid webhook id")
        if not self.token_ciphertext:
            raise ValidationError("token ciphertext is empty")
        if self.paid_until.tzinfo is None:
            raise ValidationError("paid_until must be timezone-aware")

    # ------------------------------------------------------------------ queries

    def is_paid(self, now: datetime) -> bool:
        return now < self.paid_until

    @property
    def should_receive_updates(self) -> bool:
        return self.status is BotStatus.ACTIVE

    # ------------------------------------------------------------------ commands

    def extend(self, period: timedelta, now: datetime) -> None:
        """Add paid time. Time left on the current subscription is kept, never lost."""
        if period <= timedelta(0):
            raise ValidationError("extension period must be positive")
        if self.status is BotStatus.DELETED:
            raise InvalidStateTransitionError("cannot extend a deleted bot")
        self.paid_until = max(self.paid_until, now) + period
        if self.status is BotStatus.SUSPENDED:
            self.status = BotStatus.ACTIVE

    def suspend_if_expired(self, now: datetime) -> bool:
        """Suspend an active bot whose subscription has ended. Returns True if it changed."""
        if self.status is BotStatus.ACTIVE and not self.is_paid(now):
            self.status = BotStatus.SUSPENDED
            return True
        return False

    def activate(self, paid_until: datetime) -> None:
        """Finish provisioning: the first period has been paid."""
        self._require(BotStatus.PENDING)
        if paid_until.tzinfo is None:
            raise ValidationError("paid_until must be timezone-aware")
        self.paid_until = paid_until
        self.status = BotStatus.ACTIVE

    def disable(self) -> None:
        self._require(BotStatus.ACTIVE, BotStatus.SUSPENDED)
        self.status = BotStatus.DISABLED

    def enable(self, now: datetime) -> None:
        self._require(BotStatus.DISABLED)
        self.status = BotStatus.ACTIVE if self.is_paid(now) else BotStatus.SUSPENDED

    def delete(self) -> None:
        self._require(BotStatus.PENDING, BotStatus.ACTIVE, BotStatus.SUSPENDED, BotStatus.DISABLED)
        self.status = BotStatus.DELETED

    def rotate_token(self, *, telegram_bot_id: int, ciphertext: bytes, fingerprint: str) -> None:
        """Replace the token after the owner revoked it in @BotFather.

        The new token must belong to the same Telegram bot. Competitors did a blind
        ``str_replace`` and let a token for a different bot be attached (ANALYSIS.md §3.2).
        """
        if self.status is BotStatus.DELETED:
            raise InvalidStateTransitionError("cannot rotate token of a deleted bot")
        if telegram_bot_id != self.telegram_bot_id:
            raise ValidationError("token belongs to a different bot")
        if not ciphertext:
            raise ValidationError("token ciphertext is empty")
        self.token_ciphertext = ciphertext
        self.token_fingerprint = fingerprint

    def _require(self, *allowed: BotStatus) -> None:
        if self.status not in allowed:
            raise InvalidStateTransitionError(f"bot is {self.status}")
