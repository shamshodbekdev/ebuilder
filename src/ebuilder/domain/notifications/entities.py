"""Platform notifications, delivered through a transactional outbox.

A notification is recorded in the same database transaction as the event it reports (for
example, the ledger credit of a deposit), and a worker job delivers it afterwards. So a
notification is never sent for a change that was rolled back, and never lost because a
process died between committing and sending.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING, NewType, Self

from ebuilder.domain.shared.errors import InvalidStateTransitionError, ValidationError

if TYPE_CHECKING:
    from datetime import date

    from ebuilder.domain.billing.entities import Deposit
    from ebuilder.domain.bots.entities import Bot
    from ebuilder.domain.users.entities import UserId

NotificationId = NewType("NotificationId", int)

Payload = Mapping[str, str | int]

# Delivery is retried with exponential backoff: 1, 2, 4 ... 32 min, then 1 h (the cap). Eight
# attempts span about two hours, long enough to ride out a Telegram or network outage.
MAX_ATTEMPTS = 8
_FIRST_RETRY = timedelta(minutes=1)
_MAX_RETRY = timedelta(hours=1)
_MAX_ERROR = 200


class NotificationKind(StrEnum):
    DEPOSIT_CREDITED = "deposit_credited"
    BOT_SUSPENDED = "bot_suspended"  # to the owner, when the subscription ran out
    DAILY_SUMMARY = "daily_summary"  # to the platform admin


class NotificationStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    FAILED = "failed"  # gave up: the user blocked the bot, or every retry failed


@dataclass(slots=True, kw_only=True)
class Notification:
    """One message for one platform user.

    ``dedupe_key`` identifies the event being reported; it is unique, so recording the same
    event twice yields a single message. ``payload`` holds the facts as of the event (the
    credited amount); things that should be current when the message is read, such as the
    balance and the user's language, are looked up at delivery time.
    """

    user_id: UserId
    kind: NotificationKind
    dedupe_key: str
    payload: Payload
    next_attempt_at: datetime
    status: NotificationStatus = NotificationStatus.PENDING
    attempts: int = 0
    last_error: str | None = None
    sent_at: datetime | None = None
    id: NotificationId | None = None
    created_at: datetime | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if not self.dedupe_key or len(self.dedupe_key) > 128:
            raise ValidationError("dedupe key must be 1-128 characters")
        if self.next_attempt_at.tzinfo is None:
            raise ValidationError("next_attempt_at must be timezone-aware")

    @classmethod
    def deposit_credited(cls, deposit: Deposit, now: datetime) -> Self:
        return cls(
            user_id=deposit.user_id,
            kind=NotificationKind.DEPOSIT_CREDITED,
            dedupe_key=f"deposit:{deposit.id}",
            payload={"amount": deposit.amount.tiyin, "provider": deposit.provider.value},
            next_attempt_at=now,
        )

    @classmethod
    def bot_suspended(cls, bot: Bot, now: datetime) -> Self:
        # Keyed by the period that ended: after a renewal, the next expiry is a new event.
        return cls(
            user_id=bot.owner_id,
            kind=NotificationKind.BOT_SUSPENDED,
            dedupe_key=f"bot_suspended:{bot.id}:{bot.paid_until.isoformat()}",
            payload={"username": bot.username, "paid_until": bot.paid_until.isoformat()},
            next_attempt_at=now,
        )

    @classmethod
    def daily_summary(cls, admin: UserId, day: date, payload: Payload, now: datetime) -> Self:
        return cls(
            user_id=admin,
            kind=NotificationKind.DAILY_SUMMARY,
            dedupe_key=f"daily_summary:{day.isoformat()}",
            payload={"day": day.isoformat(), **payload},
            next_attempt_at=now,
        )

    # ------------------------------------------------------------------ delivery outcomes

    def mark_sent(self, now: datetime) -> None:
        self._require_pending()
        self.attempts += 1
        self.status = NotificationStatus.SENT
        self.sent_at = now
        self.last_error = None

    def give_up(self, reason: str) -> None:
        """Stop trying: retrying cannot help (e.g. the user blocked the bot)."""
        self._require_pending()
        self.attempts += 1
        self.status = NotificationStatus.FAILED
        self.last_error = reason[:_MAX_ERROR]

    def retry_later(
        self, now: datetime, reason: str, *, not_before: timedelta | None = None
    ) -> bool:
        """Schedule another attempt after a transient failure.

        ``not_before`` is a minimum delay requested by Telegram (``retry_after``). Returns
        False, and gives up, once ``MAX_ATTEMPTS`` have been made.
        """
        self._require_pending()
        if self.attempts + 1 >= MAX_ATTEMPTS:
            self.give_up(reason)
            return False
        self.attempts += 1
        backoff = min(_FIRST_RETRY * 2 ** (self.attempts - 1), _MAX_RETRY)
        self.next_attempt_at = now + max(backoff, not_before or timedelta(0))
        self.last_error = reason[:_MAX_ERROR]
        return True

    def _require_pending(self) -> None:
        if self.status is not NotificationStatus.PENDING:
            raise InvalidStateTransitionError(f"notification is {self.status}")
