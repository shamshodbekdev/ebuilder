from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from ebuilder.domain.notifications.entities import (
    Notification,
    NotificationId,
    NotificationKind,
    NotificationStatus,
)
from ebuilder.domain.users.entities import UserId
from ebuilder.infrastructure.db.models import NotificationModel

if TYPE_CHECKING:
    from datetime import datetime

    from sqlalchemy.ext.asyncio import AsyncSession


class SqlNotificationRepository:
    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def add(self, notification: Notification) -> bool:
        stmt = (
            insert(NotificationModel)
            .values(
                user_id=notification.user_id,
                kind=notification.kind.value,
                dedupe_key=notification.dedupe_key,
                payload=dict(notification.payload),
                status=notification.status.value,
                attempts=notification.attempts,
                next_attempt_at=notification.next_attempt_at,
            )
            .on_conflict_do_nothing(constraint="uq_notifications_dedupe_key")
            .returning(NotificationModel.id, NotificationModel.created_at)
        )
        row = (await self._session.execute(stmt)).one_or_none()
        if row is None:
            return False
        notification.id, notification.created_at = NotificationId(row.id), row.created_at
        return True

    async def claim_next(self, now: datetime) -> Notification | None:
        stmt = (
            select(NotificationModel)
            .where(
                NotificationModel.status == NotificationStatus.PENDING.value,
                NotificationModel.next_attempt_at <= now,
            )
            .order_by(NotificationModel.next_attempt_at, NotificationModel.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        row = await self._session.scalar(stmt)
        return _to_entity(row) if row else None

    async def save(self, notification: Notification) -> None:
        row = await self._session.get(NotificationModel, notification.id)
        if row is None:
            raise LookupError(f"notification {notification.id} does not exist")
        row.status = notification.status.value
        row.attempts = notification.attempts
        row.next_attempt_at = notification.next_attempt_at
        row.sent_at = notification.sent_at
        row.last_error = notification.last_error
        await self._session.flush()


def _to_entity(row: NotificationModel) -> Notification:
    return Notification(
        id=NotificationId(row.id),
        user_id=UserId(row.user_id),
        kind=NotificationKind(row.kind),
        dedupe_key=row.dedupe_key,
        payload=dict(row.payload),
        status=NotificationStatus(row.status),
        attempts=row.attempts,
        next_attempt_at=row.next_attempt_at,
        sent_at=row.sent_at,
        last_error=row.last_error,
        created_at=row.created_at,
    )
