"""Feedback template: messages from a tenant bot's users to its owner, and the owner's replies.

A feedback message is relayed to the owner's private chat with the bot. The owner answers by
replying to the relayed copy, so the copy's message id is what links a reply back to the
sender. Delivery is a two-step saga (accept, then record the delivery outcome) because the
owner-side message id is only known after the Telegram call.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, NewType

from ebuilder.domain.shared.errors import DomainError, InvalidStateTransitionError

if TYPE_CHECKING:
    from collections.abc import Iterable
    from datetime import datetime

    from ebuilder.domain.bots.entities import BotId

FeedbackId = NewType("FeedbackId", int)


class FeedbackStatus(StrEnum):
    PENDING = "pending"  # accepted, relay to the owner in progress
    DELIVERED = "delivered"  # relayed; the owner can reply to it
    FAILED = "failed"  # the owner could not be reached; does not count against the sender


class FeedbackSenderBlockedError(DomainError):
    code = "feedback.sender_blocked"


class FeedbackRateLimitedError(DomainError):
    code = "feedback.rate_limited"

    def __init__(self, retry_after: timedelta) -> None:
        super().__init__(f"retry after {int(retry_after.total_seconds())}s")
        self.retry_after = retry_after


@dataclass(slots=True, kw_only=True)
class Feedback:
    bot_id: BotId
    sender_telegram_id: int
    # The sender's original message: used for Telegram-retry deduplication and to thread the
    # owner's answer as a reply to it.
    sender_message_id: int
    status: FeedbackStatus = FeedbackStatus.PENDING
    owner_message_id: int | None = None
    created_at: datetime | None = None
    answered_at: datetime | None = None
    id: FeedbackId | None = None

    def mark_delivered(self, owner_message_id: int) -> None:
        self._require(FeedbackStatus.PENDING)
        self.status = FeedbackStatus.DELIVERED
        self.owner_message_id = owner_message_id

    def mark_failed(self) -> None:
        self._require(FeedbackStatus.PENDING)
        self.status = FeedbackStatus.FAILED

    def mark_answered(self, now: datetime) -> None:
        """Record the owner's first answer; later answers keep the original time."""
        self._require(FeedbackStatus.DELIVERED)
        if self.answered_at is None:
            self.answered_at = now

    def _require(self, status: FeedbackStatus) -> None:
        if self.status is not status:
            raise InvalidStateTransitionError(f"feedback is {self.status}, expected {status}")


@dataclass(frozen=True, slots=True)
class FeedbackPolicy:
    """Spam protection: at most ``max_messages`` per sender in any sliding ``window``."""

    max_messages: int = 5
    window: timedelta = timedelta(minutes=10)

    def retry_after(self, sent_at: Iterable[datetime], now: datetime) -> timedelta | None:
        """How long the sender must wait, or None if another message is allowed now."""
        recent = sorted(t for t in sent_at if t > now - self.window)
        if len(recent) < self.max_messages:
            return None
        # The window frees up when the oldest message that still fills the quota leaves it.
        return recent[-self.max_messages] + self.window - now


@dataclass(frozen=True, slots=True)
class FeedbackStats:
    total: int
    since: int  # received since the requested time
    unanswered: int  # delivered and not yet answered
