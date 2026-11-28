from __future__ import annotations

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.errors import InvalidStateTransitionError
from ebuilder.domain.tenants.feedback import Feedback, FeedbackPolicy, FeedbackStatus
from ebuilder.domain.tenants.members import TenantMember

NOW = datetime(2026, 11, 28, 12, 0, tzinfo=UTC)


def feedback() -> Feedback:
    return Feedback(bot_id=BotId(uuid4()), sender_telegram_id=7, sender_message_id=1)


def test_delivery_then_answer() -> None:
    f = feedback()
    f.mark_delivered(555)
    assert (f.status, f.owner_message_id) == (FeedbackStatus.DELIVERED, 555)
    f.mark_answered(NOW)
    f.mark_answered(NOW + timedelta(hours=1))  # a second answer keeps the first time
    assert f.answered_at == NOW


def test_failed_feedback_cannot_be_delivered_or_answered() -> None:
    f = feedback()
    f.mark_failed()
    with pytest.raises(InvalidStateTransitionError):
        f.mark_delivered(1)
    with pytest.raises(InvalidStateTransitionError):
        f.mark_answered(NOW)


def test_pending_feedback_cannot_be_answered_or_delivered_twice() -> None:
    f = feedback()
    with pytest.raises(InvalidStateTransitionError):
        f.mark_answered(NOW)
    f.mark_delivered(1)
    with pytest.raises(InvalidStateTransitionError):
        f.mark_delivered(2)
    with pytest.raises(InvalidStateTransitionError):
        f.mark_failed()


class TestPolicy:
    policy = FeedbackPolicy(max_messages=3, window=timedelta(minutes=10))

    def test_allows_up_to_the_limit(self) -> None:
        sent = [NOW - timedelta(minutes=m) for m in (1, 2)]
        assert self.policy.retry_after(sent, NOW) is None

    def test_blocks_at_the_limit_until_the_oldest_leaves_the_window(self) -> None:
        sent = [NOW - timedelta(minutes=m) for m in (1, 2, 8)]
        assert self.policy.retry_after(sent, NOW) == timedelta(minutes=2)

    def test_ignores_messages_outside_the_window(self) -> None:
        sent = [NOW - timedelta(minutes=m) for m in (1, 2, 10, 30)]
        assert self.policy.retry_after(sent, NOW) is None

    def test_wait_is_counted_from_the_message_that_fills_the_quota(self) -> None:
        # Five recent messages, quota three: waiting for one to expire is not enough.
        sent = [NOW - timedelta(minutes=m) for m in (1, 2, 3, 4, 9)]
        assert self.policy.retry_after(sent, NOW) == timedelta(minutes=7)

    def test_order_of_input_does_not_matter(self) -> None:
        sent = [NOW - timedelta(minutes=m) for m in (8, 1, 2)]
        assert self.policy.retry_after(sent, NOW) == timedelta(minutes=2)


def test_member_block_and_unblock_report_changes() -> None:
    m = TenantMember(bot_id=BotId(uuid4()), telegram_user_id=7, first_name="A")
    assert not m.is_blocked
    assert m.block(NOW) is True
    assert m.block(NOW + timedelta(days=1)) is False
    assert m.blocked_at == NOW
    assert m.unblock() is True
    assert m.unblock() is False
    assert not m.is_blocked
