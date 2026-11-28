"""Persistence ports for data owned by tenant bots."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.tenants.members import ReferrerRank, TenantMember


class DuplicateMemberError(Exception):
    """Raised by ``TenantMemberRepository.add`` when the member already exists."""


class TenantMemberRepository(Protocol):
    async def get(self, bot_id: BotId, telegram_user_id: int) -> TenantMember | None: ...

    async def add(self, member: TenantMember) -> TenantMember:
        """Insert a member; raises ``DuplicateMemberError`` if (bot, user) already exists."""
        ...

    async def save(self, member: TenantMember) -> None:
        """Persist profile changes. The referrer is immutable and is never updated."""
        ...

    async def count(self, bot_id: BotId, *, joined_since: datetime | None = None) -> int: ...

    async def invited_count(self, bot_id: BotId, referrer_telegram_id: int) -> int: ...

    async def top_referrers(self, bot_id: BotId, *, limit: int) -> Sequence[ReferrerRank]:
        """Members with the most referrals, most first; ties broken by earliest join."""
        ...
