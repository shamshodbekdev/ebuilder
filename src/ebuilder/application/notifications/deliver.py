from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

import structlog

from ebuilder.application.ports.telegram import (
    InvalidBotTokenError,
    RecipientUnavailableError,
    TelegramApiError,
)

if TYPE_CHECKING:
    from collections.abc import Awaitable, Callable
    from datetime import datetime

    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.notifications import NotificationRenderer
    from ebuilder.application.ports.telegram import TelegramBotApi
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.notifications.entities import Notification

log = structlog.get_logger(__name__)

# Telegram allows about 30 messages per second to different users; stay below it.
SEND_INTERVAL_SECONDS = 1 / 25


class _Outcome(StrEnum):
    SENT = "sent"
    RETRY = "retry"
    FAILED = "failed"
    THROTTLED = "throttled"


@dataclass(frozen=True, slots=True)
class DeliveryReport:
    sent: int = 0
    retrying: int = 0
    failed: int = 0
    throttled: bool = False  # stopped early because Telegram asked us to slow down


class DeliverNotifications:
    """Send due notifications from the outbox through the platform bot.

    Each notification is claimed, sent and marked in its own transaction, with its row locked
    meanwhile. A crash between sending and committing can therefore repeat at most one
    message, and nothing is lost: delivery is at least once, and a duplicate is rare.
    """

    def __init__(
        self,
        uow: UnitOfWork,
        telegram: TelegramBotApi,
        renderer: NotificationRenderer,
        clock: Clock,
        *,
        token: str,
        batch_size: int = 50,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._uow = uow
        self._telegram = telegram
        self._renderer = renderer
        self._clock = clock
        self._token = token
        self._batch = batch_size
        self._sleep = sleep

    async def __call__(self) -> DeliveryReport:
        counts = dict.fromkeys(_Outcome, 0)
        for index in range(self._batch):
            if index:
                await self._sleep(SEND_INTERVAL_SECONDS)
            async with self._uow as uow:
                notification = await uow.notifications.claim_next(self._clock.now())
                if notification is None:
                    break
                outcome = await self._deliver(uow, notification)
                await uow.notifications.save(notification)
                await uow.commit()
            counts[outcome] += 1
            if outcome is _Outcome.THROTTLED:
                # Telegram applies the limit to the whole bot: stop and let the next run go on.
                log.warning("notifications.throttled", sent=counts[_Outcome.SENT])
                break
        report = DeliveryReport(
            sent=counts[_Outcome.SENT],
            retrying=counts[_Outcome.RETRY] + counts[_Outcome.THROTTLED],
            failed=counts[_Outcome.FAILED],
            throttled=counts[_Outcome.THROTTLED] > 0,
        )
        if report.sent or report.retrying or report.failed:
            log.info(
                "notifications.delivered",
                sent=report.sent,
                retrying=report.retrying,
                failed=report.failed,
            )
        return report

    async def _deliver(self, uow: UnitOfWork, notification: Notification) -> _Outcome:
        bound = log.bind(
            notification_id=notification.id,
            kind=notification.kind.value,
            user_id=notification.user_id,
        )
        now = self._clock.now()
        user = await uow.users.get(notification.user_id)
        if user is None:  # pragma: no cover - the foreign key keeps the user
            notification.give_up("user_missing")
            return _Outcome.FAILED
        balance = await uow.ledger.balance(notification.user_id)
        text = self._renderer.render(notification, language=user.language, balance=balance.amount)
        try:
            await self._telegram.send_message(self._token, user.telegram_id, text)
        except RecipientUnavailableError:
            # Blocked the bot or deleted the account: retrying cannot help.
            bound.info("notification.recipient_unavailable")
            notification.give_up("recipient_unavailable")
            return _Outcome.FAILED
        except InvalidBotTokenError:
            # The platform token itself was refused. An operator must fix the configuration;
            # pending retries then go out on their own.
            bound.critical("notification.platform_token_rejected")
            return _retry(notification, now, "platform_token_rejected")
        except TelegramApiError as exc:
            if exc.retry_after is not None:
                wait = timedelta(seconds=exc.retry_after)
                if notification.retry_later(now, "rate_limited", not_before=wait):
                    return _Outcome.THROTTLED
                return _Outcome.FAILED
            bound.warning("notification.send_failed", attempt=notification.attempts + 1)
            return _retry(notification, now, "telegram_error")
        notification.mark_sent(now)
        return _Outcome.SENT


def _retry(notification: Notification, now: datetime, reason: str) -> _Outcome:
    if notification.retry_later(now, reason):
        return _Outcome.RETRY
    log.error("notification.gave_up", notification_id=notification.id, reason=reason)
    return _Outcome.FAILED
