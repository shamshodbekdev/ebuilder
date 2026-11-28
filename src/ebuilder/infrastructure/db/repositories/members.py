from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from ebuilder.application.ports.tenants import DuplicateMemberError
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.tenants.members import ReferrerRank, TenantMember
from ebuilder.infrastructure.db.models import TenantMemberModel

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession


class SqlTenantMemberRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(
        self, bot_id: BotId, telegram_user_id: int, *, for_update: bool = False
    ) -> TenantMember | None:
        stmt = select(TenantMemberModel).where(
            TenantMemberModel.bot_id == bot_id,
            TenantMemberModel.telegram_user_id == telegram_user_id,
        )
        if for_update:
            # populate_existing: a row already in the session must be re-read under the lock.
            stmt = stmt.with_for_update().execution_options(populate_existing=True)
        row = await self._session.scalar(stmt)
        return _to_entity(row) if row else None

    async def add(self, member: TenantMember) -> TenantMember:
        row = TenantMemberModel(
            bot_id=member.bot_id,
            telegram_user_id=member.telegram_user_id,
            first_name=member.first_name,
            username=member.username,
            language=member.language,
            referrer_telegram_id=member.referrer_telegram_id,
        )
        if member.joined_at is not None:
            row.joined_at = member.joined_at
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            if "uq_tenant_members_bot_user" in str(exc.orig):
                raise DuplicateMemberError(str(exc.orig)) from exc
            raise
        await self._session.refresh(row, ["joined_at"])
        return _to_entity(row)

    async def save(self, member: TenantMember) -> None:
        row = await self._session.scalar(
            select(TenantMemberModel).where(
                TenantMemberModel.bot_id == member.bot_id,
                TenantMemberModel.telegram_user_id == member.telegram_user_id,
            )
        )
        if row is None:
            raise LookupError("member does not exist")
        row.first_name = member.first_name
        row.username = member.username
        row.language = member.language
        row.blocked_at = member.blocked_at
        await self._session.flush()

    async def count(self, bot_id: BotId, *, joined_since: datetime | None = None) -> int:
        stmt = select(func.count()).where(TenantMemberModel.bot_id == bot_id)
        if joined_since is not None:
            stmt = stmt.where(TenantMemberModel.joined_at >= joined_since)
        return int(await self._session.scalar(stmt) or 0)

    async def invited_count(self, bot_id: BotId, referrer_telegram_id: int) -> int:
        return int(
            await self._session.scalar(
                select(func.count()).where(
                    TenantMemberModel.bot_id == bot_id,
                    TenantMemberModel.referrer_telegram_id == referrer_telegram_id,
                )
            )
            or 0
        )

    async def top_referrers(self, bot_id: BotId, *, limit: int) -> Sequence[ReferrerRank]:
        referrer = aliased(TenantMemberModel)
        invited = func.count(TenantMemberModel.id).label("invited")
        rows = await self._session.execute(
            select(referrer.telegram_user_id, referrer.first_name, invited)
            .join(
                TenantMemberModel,
                (TenantMemberModel.bot_id == referrer.bot_id)
                & (TenantMemberModel.referrer_telegram_id == referrer.telegram_user_id),
            )
            .where(referrer.bot_id == bot_id)
            .group_by(referrer.telegram_user_id, referrer.first_name, referrer.joined_at)
            .order_by(invited.desc(), referrer.joined_at)
            .limit(limit)
        )
        return [ReferrerRank(r.telegram_user_id, r.first_name, int(r.invited)) for r in rows]


def _to_entity(row: TenantMemberModel) -> TenantMember:
    return TenantMember(
        bot_id=BotId(row.bot_id),
        telegram_user_id=row.telegram_user_id,
        first_name=row.first_name,
        username=row.username,
        language=row.language,
        referrer_telegram_id=row.referrer_telegram_id,
        joined_at=row.joined_at,
        blocked_at=row.blocked_at,
    )
