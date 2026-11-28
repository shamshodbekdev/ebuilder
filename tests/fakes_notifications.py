"""In-memory fake of the notification outbox (wired into ``FakeUnitOfWork``)."""

from __future__ import annotations

import copy
from typing import TYPE_CHECKING

from ebuilder.domain.notifications.entities import NotificationId, NotificationStatus

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.domain.notifications.entities import Notification
    from tests.fakes import _State


class FakeNotifications:
    def __init__(self, s: _State) -> None:
        self._s = s

    async def add(self, notification: Notification) -> bool:
        if any(n.dedupe_key == notification.dedupe_key for n in self._s.notifications.values()):
            return False
        notification.id = NotificationId(len(self._s.notifications) + 1)
        self._s.notifications[notification.id] = copy.deepcopy(notification)
        return True

    async def claim_next(self, now: datetime) -> Notification | None:
        due = [
            n
            for n in self._s.notifications.values()
            if n.status is NotificationStatus.PENDING and n.next_attempt_at <= now
        ]
        due.sort(key=lambda n: (n.next_attempt_at, n.id or 0))
        return copy.deepcopy(due[0]) if due else None

    async def save(self, notification: Notification) -> None:
        assert notification.id in self._s.notifications
        self._s.notifications[notification.id] = copy.deepcopy(notification)
