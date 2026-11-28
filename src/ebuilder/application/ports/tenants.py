"""Persistence ports for data owned by tenant bots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.tenants.feedback import Feedback, FeedbackId, FeedbackStats
    from ebuilder.domain.tenants.members import ReferrerRank, TenantMember


class DuplicateMemberError(Exception):
    """Raised by ``TenantMemberRepository.add`` when the member already exists."""


class DuplicateFeedbackError(Exception):
    """Raised by ``FeedbackRepository.add`` when the sender's message was already accepted."""


class TenantMemberRepository(Protocol):
    async def get(
        self, bot_id: BotId, telegram_user_id: int, *, for_update: bool = False
    ) -> TenantMember | None:
        """Load a member. ``for_update`` locks the row until the unit of work ends, which
        serialises concurrent operations on behalf of the same member."""
        ...

    async def add(self, member: TenantMember) -> TenantMember:
        """Insert a member; raises ``DuplicateMemberError`` if (bot, user) already exists."""
        ...

    async def save(self, member: TenantMember) -> None:
        """Persist profile and block changes. The referrer is immutable and never updated."""
        ...

    async def count(self, bot_id: BotId, *, joined_since: datetime | None = None) -> int: ...

    async def invited_count(self, bot_id: BotId, referrer_telegram_id: int) -> int: ...

    async def top_referrers(self, bot_id: BotId, *, limit: int) -> Sequence[ReferrerRank]:
        """Members with the most referrals, most first; ties broken by earliest join."""
        ...


class FeedbackRepository(Protocol):
    async def add(self, feedback: Feedback) -> Feedback:
        """Insert and return it with its id. Raises ``DuplicateFeedbackError`` if the same
        sender message was already accepted (a redelivered Telegram update)."""
        ...

    async def get(self, feedback_id: FeedbackId) -> Feedback | None: ...

    async def by_owner_message(self, bot_id: BotId, owner_message_id: int) -> Feedback | None:
        """The feedback whose relayed copy in the owner's chat has this message id."""
        ...

    async def save(self, feedback: Feedback) -> None:
        """Persist status, owner message id and answer time."""
        ...

    async def sent_since(
        self, bot_id: BotId, sender_telegram_id: int, since: datetime
    ) -> Sequence[datetime]:
        """Creation times of the sender's feedback since ``since``, excluding failed ones."""
        ...

    async def stats(self, bot_id: BotId, *, since: datetime) -> FeedbackStats: ...
