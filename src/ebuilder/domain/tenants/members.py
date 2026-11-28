"""End users of tenant bots ("members"), and the referral rules built on them."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ebuilder.domain.shared.errors import ValidationError

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.domain.bots.entities import BotId

_REF_PAYLOAD = re.compile(r"^ref_(\d{1,15})$")


@dataclass(slots=True, kw_only=True)
class TenantMember:
    """A Telegram user who has started a tenant bot. Unique per (bot, Telegram user)."""

    bot_id: BotId
    telegram_user_id: int
    first_name: str
    username: str | None = None
    language: str = "uz"
    # Who invited this member. Set at most once, at first join, and never changed afterwards.
    referrer_telegram_id: int | None = None
    joined_at: datetime | None = None
    # Set when the bot owner blocks this member (e.g. a spammer in the feedback template).
    blocked_at: datetime | None = None

    def __post_init__(self) -> None:
        if self.telegram_user_id <= 0:
            raise ValidationError("telegram_user_id must be positive")
        if self.referrer_telegram_id == self.telegram_user_id:
            raise ValidationError("a member cannot refer themselves")

    @property
    def is_blocked(self) -> bool:
        return self.blocked_at is not None

    def block(self, now: datetime) -> bool:
        """Block the member; returns False if they already were (the first time is kept)."""
        if self.blocked_at is not None:
            return False
        self.blocked_at = now
        return True

    def unblock(self) -> bool:
        """Unblock the member; returns False if they were not blocked."""
        if self.blocked_at is None:
            return False
        self.blocked_at = None
        return True


def referral_payload(telegram_user_id: int) -> str:
    """The /start payload of a member's invite link (t.me/<bot>?start=<payload>)."""
    return f"ref_{telegram_user_id}"


def parse_referrer(payload: str | None, *, joining_user_id: int) -> int | None:
    """Referrer id from a /start payload, or None if absent, malformed or self-referral.

    Whether the referrer actually is a member of the bot is checked by the use case.
    """
    match = _REF_PAYLOAD.match((payload or "").strip())
    if match is None:
        return None
    referrer = int(match.group(1))
    return None if referrer in (0, joining_user_id) else referrer


@dataclass(frozen=True, slots=True)
class ReferrerRank:
    telegram_user_id: int
    first_name: str
    invited: int
