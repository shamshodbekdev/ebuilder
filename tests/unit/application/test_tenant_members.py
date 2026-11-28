from __future__ import annotations

from datetime import timedelta
from uuid import uuid4

import pytest

from ebuilder.application.tenants.members import JoinBot, JoinCommand
from ebuilder.application.tenants.referral import (
    GetAudienceStats,
    GetInvitedCount,
    GetLeaderboard,
)
from ebuilder.domain.bots.entities import BotId
from tests import fakes
from tests.fakes import FakeClock, FakeDatabase, FakeUnitOfWork

BOT = BotId(uuid4())
OTHER_BOT = BotId(uuid4())


@pytest.fixture
def db() -> FakeDatabase:
    return FakeDatabase()


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


def cmd(user: int, payload: str | None = None, bot: BotId = BOT, **kw: str) -> JoinCommand:
    return JoinCommand(
        bot_id=bot,
        telegram_user_id=user,
        first_name=kw.get("name", f"U{user}"),
        username=kw.get("username"),
        language_code=kw.get("lang", "uz"),
        start_payload=payload,
    )


async def test_first_join_creates_member(db: FakeDatabase, clock: FakeClock) -> None:
    result = await JoinBot(FakeUnitOfWork(db), clock)(cmd(1, lang="ru-RU"))
    assert result.is_new
    assert result.member.language == "ru"
    assert result.member.joined_at == clock.now()
    assert result.credited_referrer is None


async def test_referral_is_credited_once_and_only_for_members(
    db: FakeDatabase, clock: FakeClock
) -> None:
    join = JoinBot(FakeUnitOfWork(db), clock)
    await join(cmd(1))
    credited = await join(cmd(2, "ref_1"))
    assert credited.credited_referrer == 1
    # Joining again, even with another link, changes nothing.
    await join(cmd(3))
    again = await join(cmd(2, "ref_3"))
    assert not again.is_new
    assert again.member.referrer_telegram_id == 1
    assert again.credited_referrer is None
    assert await GetInvitedCount(FakeUnitOfWork(db))(BOT, 1) == 1
    assert await GetInvitedCount(FakeUnitOfWork(db))(BOT, 3) == 0


@pytest.mark.parametrize("payload", ["ref_99", "ref_2", "garbage", "ref_1"])
async def test_invalid_referrers_are_ignored(
    db: FakeDatabase, clock: FakeClock, payload: str
) -> None:
    join = JoinBot(FakeUnitOfWork(db), clock)
    await join(cmd(1, bot=OTHER_BOT))  # member of a different bot only
    result = await join(cmd(2, payload))
    assert result.member.referrer_telegram_id is None


async def test_profile_changes_are_synced(db: FakeDatabase, clock: FakeClock) -> None:
    join = JoinBot(FakeUnitOfWork(db), clock)
    await join(cmd(1, name="Ali"))
    commits = db.commits
    await join(cmd(1, name="Ali"))
    assert db.commits == commits
    renamed = await join(cmd(1, name="Vali", username="vali"))
    assert (renamed.member.first_name, renamed.member.username) == ("Vali", "vali")


async def test_lost_insert_race_returns_winner(
    db: FakeDatabase, clock: FakeClock, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first read misses a row that a concurrent /start inserts just before ours."""
    join = JoinBot(FakeUnitOfWork(db), clock)
    await join(cmd(1, name="Winner"))
    real_get = fakes._Members.get
    calls = 0

    async def stale_get(self: fakes._Members, bot_id: BotId, user: int) -> object:
        nonlocal calls
        calls += 1
        return None if calls == 1 else await real_get(self, bot_id, user)

    monkeypatch.setattr(fakes._Members, "get", stale_get)
    result = await join(cmd(1, name="Loser"))
    assert not result.is_new
    assert result.member.first_name == "Winner"


async def test_leaderboard_and_audience(db: FakeDatabase, clock: FakeClock) -> None:
    join = JoinBot(FakeUnitOfWork(db), clock)
    for user in (1, 2, 3):
        await join(cmd(user))
        clock.current += timedelta(minutes=1)
    for friend, referrer in ((10, 2), (11, 2), (12, 1), (13, 3)):
        await join(cmd(friend, f"ref_{referrer}"))
    top = await GetLeaderboard(FakeUnitOfWork(db))(BOT)
    assert [(r.telegram_user_id, r.invited) for r in top] == [(2, 2), (1, 1), (3, 1)]

    clock.current += timedelta(hours=25)
    await join(cmd(20))
    stats = await GetAudienceStats(FakeUnitOfWork(db), clock)(BOT)
    assert (stats.total, stats.last_24h) == (8, 1)
    assert len(stats.top) == 3
