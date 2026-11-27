from __future__ import annotations

from dataclasses import replace
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest

from ebuilder.domain.bots.entities import Bot, BotId, BotStatus
from ebuilder.domain.shared.errors import InvalidStateTransitionError, ValidationError
from ebuilder.domain.users.entities import UserId

NOW = datetime(2026, 11, 27, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


def make(**overrides: object) -> Bot:
    fields: dict[str, object] = {
        "id": BotId(uuid4()),
        "owner_id": UserId(1),
        "telegram_bot_id": 777,
        "username": "shop_helper_bot",
        "template_code": "referral",
        "token_ciphertext": b"\x01cipher",
        "token_fingerprint": "ab12cd34",
        "webhook_id": "w" * 22,
        "status": BotStatus.ACTIVE,
        "paid_until": NOW + DAY,
    }
    fields.update(overrides)
    return Bot(**fields)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    "overrides",
    [
        {"username": "not_a_b0t"},
        {"username": "ab_bot"[:4]},
        {"telegram_bot_id": 0},
        {"template_code": "Bad Code"},
        {"webhook_id": "short"},
        {"token_ciphertext": b""},
        {"paid_until": NOW.replace(tzinfo=None)},
    ],
)
def test_invariants(overrides: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        make(**overrides)


def test_username_suffix_is_case_insensitive() -> None:
    assert make(username="ShopHelperBot").username == "ShopHelperBot"


def test_extend_adds_to_remaining_time() -> None:
    bot = make(paid_until=NOW + 3 * DAY)
    bot.extend(7 * DAY, NOW)
    assert bot.paid_until == NOW + 10 * DAY


def test_extend_after_expiry_counts_from_now_and_reactivates() -> None:
    bot = make(paid_until=NOW - 5 * DAY, status=BotStatus.SUSPENDED)
    bot.extend(7 * DAY, NOW)
    assert bot.paid_until == NOW + 7 * DAY
    assert bot.status is BotStatus.ACTIVE


def test_extend_rejects_non_positive_period_and_deleted_bot() -> None:
    with pytest.raises(ValidationError):
        make().extend(timedelta(0), NOW)
    with pytest.raises(InvalidStateTransitionError):
        make(status=BotStatus.DELETED).extend(DAY, NOW)


def test_suspend_if_expired() -> None:
    bot = make(paid_until=NOW)
    assert bot.suspend_if_expired(NOW) is True
    assert bot.status is BotStatus.SUSPENDED
    assert bot.suspend_if_expired(NOW) is False


def test_disabled_bot_is_not_auto_suspended_and_enable_respects_payment() -> None:
    bot = make(paid_until=NOW - DAY)
    bot.disable()
    assert bot.suspend_if_expired(NOW) is False
    bot.enable(NOW)
    assert bot.status is BotStatus.SUSPENDED
    paid = make()
    paid.disable()
    paid.enable(NOW)
    assert paid.status is BotStatus.ACTIVE
    assert paid.should_receive_updates


def test_delete_is_terminal() -> None:
    bot = make()
    bot.delete()
    with pytest.raises(InvalidStateTransitionError):
        bot.delete()
    with pytest.raises(InvalidStateTransitionError):
        bot.disable()


def test_rotate_token_requires_same_telegram_bot() -> None:
    bot = make()
    with pytest.raises(ValidationError):
        bot.rotate_token(telegram_bot_id=999, ciphertext=b"new", fingerprint="ffff0000")
    bot.rotate_token(telegram_bot_id=777, ciphertext=b"new", fingerprint="ffff0000")
    assert bot.token_ciphertext == b"new"
    deleted = replace(make(), status=BotStatus.DELETED)
    with pytest.raises(InvalidStateTransitionError):
        deleted.rotate_token(telegram_bot_id=777, ciphertext=b"new", fingerprint="x")


def test_pending_bot_activation() -> None:
    bot = make(status=BotStatus.PENDING, paid_until=NOW)
    assert not bot.should_receive_updates
    bot.activate(NOW + 30 * DAY)
    assert bot.status is BotStatus.ACTIVE
    assert bot.paid_until == NOW + 30 * DAY
    with pytest.raises(InvalidStateTransitionError):
        bot.activate(NOW + 60 * DAY)
    with pytest.raises(ValidationError):
        make(status=BotStatus.PENDING).activate(NOW.replace(tzinfo=None))


def test_pending_reservation_can_be_released() -> None:
    bot = make(status=BotStatus.PENDING)
    bot.delete()
    assert bot.status is BotStatus.DELETED
