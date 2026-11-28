from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ebuilder.application.ports.tenants import DuplicateFeedbackError
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.tenants.feedback import (
    Feedback,
    FeedbackId,
    FeedbackStats,
    FeedbackStatus,
)
from ebuilder.infrastructure.db.models import FeedbackMessageModel

if TYPE_CHECKING:
    from collections.abc import Sequence
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession

_M = FeedbackMessageModel


class SqlFeedbackRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, feedback: Feedback) -> Feedback:
        row = _M(
            bot_id=feedback.bot_id,
            sender_telegram_id=feedback.sender_telegram_id,
            sender_message_id=feedback.sender_message_id,
            status=str(feedback.status),
            owner_message_id=feedback.owner_message_id,
            answered_at=feedback.answered_at,
        )
        if feedback.created_at is not None:
            row.created_at = feedback.created_at
        try:
            async with self._session.begin_nested():
                self._session.add(row)
                await self._session.flush()
        except IntegrityError as exc:
            if "uq_feedback_messages_sender_message" in str(exc.orig):
                raise DuplicateFeedbackError(str(exc.orig)) from exc
            raise
        await self._session.refresh(row, ["created_at"])
        return _to_entity(row)

    async def get(self, feedback_id: FeedbackId) -> Feedback | None:
        row = await self._session.get(_M, feedback_id)
        return _to_entity(row) if row else None

    async def by_owner_message(self, bot_id: BotId, owner_message_id: int) -> Feedback | None:
        row = await self._session.scalar(
            select(_M).where(_M.bot_id == bot_id, _M.owner_message_id == owner_message_id)
        )
        return _to_entity(row) if row else None

    async def save(self, feedback: Feedback) -> None:
        row = await self._session.get(_M, feedback.id)
        if row is None:
            raise LookupError("feedback does not exist")
        row.status = str(feedback.status)
        row.owner_message_id = feedback.owner_message_id
        row.answered_at = feedback.answered_at
        await self._session.flush()

    async def sent_since(
        self, bot_id: BotId, sender_telegram_id: int, since: datetime
    ) -> Sequence[datetime]:
        rows = await self._session.scalars(
            select(_M.created_at)
            .where(
                _M.bot_id == bot_id,
                _M.sender_telegram_id == sender_telegram_id,
                _M.created_at > since,
                _M.status != FeedbackStatus.FAILED.value,
            )
            .order_by(_M.created_at)
        )
        return list(rows)

    async def stats(self, bot_id: BotId, *, since: datetime) -> FeedbackStats:
        not_failed = _M.status != FeedbackStatus.FAILED.value
        row = (
            await self._session.execute(
                select(
                    func.count().filter(not_failed),
                    func.count().filter(not_failed, _M.created_at >= since),
                    func.count().filter(
                        _M.status == FeedbackStatus.DELIVERED.value, _M.answered_at.is_(None)
                    ),
                ).where(_M.bot_id == bot_id)
            )
        ).one()
        return FeedbackStats(total=int(row[0]), since=int(row[1]), unanswered=int(row[2]))


def _to_entity(row: FeedbackMessageModel) -> Feedback:
    return Feedback(
        id=FeedbackId(row.id),
        bot_id=BotId(row.bot_id),
        sender_telegram_id=row.sender_telegram_id,
        sender_message_id=row.sender_message_id,
        status=FeedbackStatus(row.status),
        owner_message_id=row.owner_message_id,
        created_at=row.created_at,
        answered_at=row.answered_at,
    )
