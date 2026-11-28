"""Read models for the referral template."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Sequence

    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.tenants.members import ReferrerRank

LEADERBOARD_SIZE = 10


@dataclass(frozen=True, slots=True)
class AudienceStats:
    total: int
    last_24h: int
    top: Sequence[ReferrerRank]


class GetInvitedCount:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId, telegram_user_id: int) -> int:
        async with self._uow as uow:
            return await uow.members.invited_count(bot_id, telegram_user_id)


class GetLeaderboard:
    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId) -> Sequence[ReferrerRank]:
        async with self._uow as uow:
            return await uow.members.top_referrers(bot_id, limit=LEADERBOARD_SIZE)


class GetAudienceStats:
    """Owner-only statistics."""

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, bot_id: BotId) -> AudienceStats:
        since = self._clock.now() - timedelta(hours=24)
        async with self._uow as uow:
            return AudienceStats(
                total=await uow.members.count(bot_id),
                last_24h=await uow.members.count(bot_id, joined_since=since),
                top=await uow.members.top_referrers(bot_id, limit=3),
            )
