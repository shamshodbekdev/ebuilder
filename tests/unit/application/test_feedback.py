from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.tenants.feedback import (
    AcceptFeedback,
    AcceptFeedbackCommand,
    FindFeedbackByOwnerMessage,
    GetFeedbackOverview,
    MarkFeedbackAnswered,
    RecordFeedbackDelivery,
)
from ebuilder.application.tenants.members import JoinBot, JoinCommand, SetMemberBlocked
from ebuilder.domain.bots.entities import BotId
from ebuilder.domain.shared.errors import InvalidStateTransitionError, NotFoundError
from ebuilder.domain.tenants.feedback import (
    Feedback,
    FeedbackId,
    FeedbackPolicy,
    FeedbackRateLimitedError,
    FeedbackSenderBlockedError,
    FeedbackStatus,
)
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork

BOT = BotId(uuid4())
OTHER_BOT = BotId(uuid4())
POLICY = FeedbackPolicy(max_messages=3, window=timedelta(minutes=10))


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


class World:
    def __init__(self, db: FakeDatabase, clock: FakeClock) -> None:
        self.db, self.clock = db, clock
        self._message_ids = iter(range(1, 10_000))

    def uow(self) -> FakeUnitOfWork:
        return FakeUnitOfWork(self.db)

    async def join(self, user: int, bot: BotId = BOT) -> None:
        await JoinBot(self.uow(), self.clock)(JoinCommand(bot, user, f"U{user}", None, "uz"))

    async def accept(
        self, user: int, message_id: int | None = None, bot: BotId = BOT
    ) -> Feedback | None:
        cmd = AcceptFeedbackCommand(bot, user, message_id or next(self._message_ids))
        return await AcceptFeedback(self.uow(), self.clock, POLICY)(cmd)

    async def deliver(self, feedback_id: FeedbackId | None, owner_message_id: int | None) -> None:
        assert feedback_id is not None
        await RecordFeedbackDelivery(self.uow())(feedback_id, owner_message_id)


@pytest.fixture
def world(db: FakeDatabase, clock: FakeClock) -> World:
    return World(db, clock)


async def test_accept_records_pending_feedback(world: World) -> None:
    await world.join(7)
    feedback = await world.accept(7, message_id=42)
    assert feedback is not None
    assert (feedback.status, feedback.sender_message_id) == (FeedbackStatus.PENDING, 42)
    assert feedback.created_at == world.clock.now()
    assert len(world.db.state.feedback) == 1


async def test_non_member_cannot_send(world: World) -> None:
    with pytest.raises(NotFoundError):
        await world.accept(7)
    await world.join(7, bot=OTHER_BOT)  # membership is per bot
    with pytest.raises(NotFoundError):
        await world.accept(7)


async def test_blocked_member_cannot_send_until_unblocked(world: World) -> None:
    await world.join(7)
    block = SetMemberBlocked(world.uow(), world.clock)
    assert await block(BOT, 7, blocked=True) is True
    with pytest.raises(FeedbackSenderBlockedError):
        await world.accept(7)
    assert world.db.state.feedback == {}
    assert await SetMemberBlocked(world.uow(), world.clock)(BOT, 7, blocked=False) is True
    assert await world.accept(7) is not None


async def test_blocking_unknown_member_is_not_found(world: World) -> None:
    with pytest.raises(NotFoundError):
        await SetMemberBlocked(world.uow(), world.clock)(BOT, 99, blocked=True)


async def test_redelivered_update_is_ignored(world: World) -> None:
    await world.join(7)
    assert await world.accept(7, message_id=5) is not None
    assert await world.accept(7, message_id=5) is None
    assert len(world.db.state.feedback) == 1


async def test_rate_limit_reports_the_wait(world: World) -> None:
    await world.join(7)
    for minute in range(3):
        world.clock.current += timedelta(minutes=minute and 1)
        feedback = await world.accept(7)
        assert feedback is not None
        await world.deliver(feedback.id, 100 + minute)
    with pytest.raises(FeedbackRateLimitedError) as caught:
        await world.accept(7)
    # The first of three was sent 2 minutes ago, so it leaves the 10 minute window in 8.
    assert caught.value.retry_after == timedelta(minutes=8)
    world.clock.current += timedelta(minutes=8)
    assert await world.accept(7) is not None


async def test_rate_limit_is_per_sender_and_per_bot(world: World) -> None:
    for user in (7, 8):
        await world.join(user)
    await world.join(7, bot=OTHER_BOT)
    for _ in range(3):
        await world.accept(7)
    assert await world.accept(8) is not None
    assert await world.accept(7, bot=OTHER_BOT) is not None


async def test_failed_deliveries_do_not_count_against_the_sender(world: World) -> None:
    await world.join(7)
    for _ in range(5):
        feedback = await world.accept(7)
        assert feedback is not None
        await world.deliver(feedback.id, None)
    assert all(f.status is FeedbackStatus.FAILED for f in world.db.state.feedback.values())
    assert await world.accept(7) is not None


async def test_delivery_links_the_owner_message(world: World) -> None:
    await world.join(7)
    feedback = await world.accept(7)
    assert feedback is not None
    await world.deliver(feedback.id, 900)
    find = FindFeedbackByOwnerMessage(world.uow())
    found = await find(BOT, 900)
    assert found is not None
    assert (found.id, found.status) == (feedback.id, FeedbackStatus.DELIVERED)
    assert await find(OTHER_BOT, 900) is None  # another owner's bot cannot reach it
    assert await find(BOT, 901) is None


async def test_delivery_outcome_is_recorded_once(world: World) -> None:
    await world.join(7)
    feedback = await world.accept(7)
    assert feedback is not None
    await world.deliver(feedback.id, 900)
    with pytest.raises(InvalidStateTransitionError):
        await world.deliver(feedback.id, None)
    with pytest.raises(NotFoundError):
        await world.deliver(FeedbackId(404), 1)


async def test_mark_answered_keeps_the_first_answer_time(world: World) -> None:
    await world.join(7)
    feedback = await world.accept(7)
    assert feedback is not None and feedback.id is not None
    await world.deliver(feedback.id, 900)
    answered_at = world.clock.now()
    await MarkFeedbackAnswered(world.uow(), world.clock)(feedback.id)
    world.clock.current += timedelta(hours=1)
    commits = world.db.commits
    await MarkFeedbackAnswered(world.uow(), world.clock)(feedback.id)
    assert world.db.commits == commits  # nothing to write the second time
    assert world.db.state.feedback[feedback.id].answered_at == answered_at
    with pytest.raises(NotFoundError):
        await MarkFeedbackAnswered(world.uow(), world.clock)(FeedbackId(404))


async def test_overview_counts(world: World) -> None:
    for user in (7, 8, 9):
        await world.join(user)
    old = await world.accept(7)
    assert old is not None and old.id is not None
    await world.deliver(old.id, 1)
    await MarkFeedbackAnswered(world.uow(), world.clock)(old.id)
    world.clock.current += timedelta(days=2)
    recent = await world.accept(8)
    assert recent is not None
    await world.deliver(recent.id, 2)
    failed = await world.accept(9)
    assert failed is not None
    await world.deliver(failed.id, None)
    await world.accept(9)  # still pending

    overview = await GetFeedbackOverview(world.uow(), world.clock)(BOT)
    assert (overview.members, overview.total, overview.last_24h, overview.unanswered) == (
        3,
        3,
        2,
        1,
    )
