"""Use cases of the feedback template.

Relaying a message is a saga: ``AcceptFeedback`` checks the rules and records a pending row,
the handler sends the copy to the owner, and ``RecordFeedbackDelivery`` stores the outcome.
Accepting first (under a lock on the sender's member row) is what makes the spam limit exact
under concurrent messages, and the unique sender-message key makes a redelivered Telegram
update a no-op instead of a second copy in the owner's chat.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.tenants import DuplicateFeedbackError
from ebuilder.domain.shared.errors import NotFoundError
from ebuilder.domain.tenants.feedback import (
    Feedback,
    FeedbackPolicy,
    FeedbackRateLimitedError,
    FeedbackSenderBlockedError,
)

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.bots.entities import BotId
    from ebuilder.domain.tenants.feedback import FeedbackId

log = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class AcceptFeedbackCommand:
    bot_id: BotId
    sender_telegram_id: int
    sender_message_id: int


class AcceptFeedback:
    """Check that a member may send feedback now, and record it as pending.

    Returns None when this exact message was already accepted (Telegram redelivered the
    update): the caller must then do nothing, so the owner never gets a message twice.

    Raises ``NotFoundError`` if the sender is not a member, ``FeedbackSenderBlockedError`` if
    the owner blocked them and ``FeedbackRateLimitedError`` when over the spam limit.
    """

    def __init__(self, uow: UnitOfWork, clock: Clock, policy: FeedbackPolicy) -> None:
        self._uow = uow
        self._clock = clock
        self._policy = policy

    async def __call__(self, cmd: AcceptFeedbackCommand) -> Feedback | None:
        now = self._clock.now()
        async with self._uow as uow:
            # The lock serialises this sender's concurrent messages, so the count below
            # cannot be read stale by two of them at once.
            member = await uow.members.get(cmd.bot_id, cmd.sender_telegram_id, for_update=True)
            if member is None:
                raise NotFoundError("sender is not a member of this bot")
            if member.is_blocked:
                raise FeedbackSenderBlockedError
            sent = await uow.feedback.sent_since(
                cmd.bot_id, cmd.sender_telegram_id, now - self._policy.window
            )
            wait = self._policy.retry_after(sent, now)
            if wait is not None:
                log.info("feedback.rate_limited", bot_id=str(cmd.bot_id))
                raise FeedbackRateLimitedError(wait)
            try:
                feedback = await uow.feedback.add(
                    Feedback(
                        bot_id=cmd.bot_id,
                        sender_telegram_id=cmd.sender_telegram_id,
                        sender_message_id=cmd.sender_message_id,
                        created_at=now,
                    )
                )
            except DuplicateFeedbackError:
                log.info("feedback.duplicate_ignored", bot_id=str(cmd.bot_id))
                return None
            await uow.commit()
        return feedback


class RecordFeedbackDelivery:
    """Store the outcome of relaying a pending feedback: the owner-side message id, or None
    if the owner could not be reached (the message then does not count against the sender)."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, feedback_id: FeedbackId, owner_message_id: int | None) -> None:
        async with self._uow as uow:
            feedback = await uow.feedback.get(feedback_id)
            if feedback is None:
                raise NotFoundError("feedback not found")
            if owner_message_id is None:
                feedback.mark_failed()
            else:
                feedback.mark_delivered(owner_message_id)
            await uow.feedback.save(feedback)
            await uow.commit()
        log.info(
            "feedback.delivery_recorded",
            bot_id=str(feedback.bot_id),
            status=str(feedback.status),
        )


class FindFeedbackByOwnerMessage:
    """Which feedback the owner is replying to, scoped to the owner's own bot."""

    def __init__(self, uow: UnitOfWork) -> None:
        self._uow = uow

    async def __call__(self, bot_id: BotId, owner_message_id: int) -> Feedback | None:
        async with self._uow as uow:
            return await uow.feedback.by_owner_message(bot_id, owner_message_id)


class MarkFeedbackAnswered:
    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, feedback_id: FeedbackId) -> None:
        async with self._uow as uow:
            feedback = await uow.feedback.get(feedback_id)
            if feedback is None:
                raise NotFoundError("feedback not found")
            if feedback.answered_at is not None:
                return
            feedback.mark_answered(self._clock.now())
            await uow.feedback.save(feedback)
            await uow.commit()


@dataclass(frozen=True, slots=True)
class FeedbackOverview:
    members: int
    total: int
    last_24h: int
    unanswered: int


class GetFeedbackOverview:
    """Numbers for the owner's statistics screen."""

    def __init__(self, uow: UnitOfWork, clock: Clock) -> None:
        self._uow = uow
        self._clock = clock

    async def __call__(self, bot_id: BotId) -> FeedbackOverview:
        async with self._uow as uow:
            members = await uow.members.count(bot_id)
            stats = await uow.feedback.stats(bot_id, since=self._clock.now() - timedelta(days=1))
        return FeedbackOverview(members, stats.total, stats.since, stats.unanswered)
