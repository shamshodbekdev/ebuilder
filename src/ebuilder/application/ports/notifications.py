"""Ports for the notification outbox and for turning notifications into message text."""

from __future__ import annotations

from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from datetime import datetime

    from ebuilder.domain.notifications.entities import Notification
    from ebuilder.domain.shared.money import Money


class NotificationRepository(Protocol):
    async def add(self, notification: Notification) -> bool:
        """Record a notification; returns False (and changes nothing) if one with the same
        ``dedupe_key`` already exists."""
        ...

    async def claim_next(self, now: datetime) -> Notification | None:
        """The oldest pending notification due at ``now``, locked until the unit of work ends.

        Rows locked by another worker are skipped rather than waited for, so concurrent
        dispatchers never deliver the same notification twice.
        """
        ...

    async def save(self, notification: Notification) -> None:
        """Persist the delivery outcome (status, attempts, schedule, error)."""
        ...


class NotificationRenderer(Protocol):
    def render(self, notification: Notification, *, language: str, balance: Money) -> str:
        """The HTML message text, in ``language``, for the user whose balance is ``balance``."""
        ...
