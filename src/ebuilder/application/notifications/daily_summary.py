from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING
from zoneinfo import ZoneInfo

import structlog

from ebuilder.domain.notifications.entities import Notification

if TYPE_CHECKING:
    from ebuilder.application.ports.clock import Clock
    from ebuilder.application.ports.uow import UnitOfWork
    from ebuilder.domain.users.entities import TelegramUserId

log = structlog.get_logger(__name__)

# The business runs on Tashkent time: "yesterday" and the report date are local.
BUSINESS_TZ = ZoneInfo("Asia/Tashkent")
WINDOW = timedelta(days=1)
EXPIRY_HORIZON = timedelta(days=3)
SAMPLE = 10


class QueueDailySummary:
    """Queue the platform admin's daily report: bots that stopped, bots about to, revenue.

    It goes through the notification outbox, so it is retried like any other message, and
    its dedupe key (the report date) keeps a re-run of the job from sending it twice. The
    admin must have started the platform bot: Telegram does not let bots message strangers.
    """

    def __init__(self, uow: UnitOfWork, clock: Clock, *, admin: TelegramUserId | None) -> None:
        self._uow = uow
        self._clock = clock
        self._admin = admin

    async def __call__(self) -> bool:
        if self._admin is None:
            return False
        now = self._clock.now()
        since = now - WINDOW
        async with self._uow as uow:
            admin = await uow.users.get_by_telegram_id(self._admin)
            if admin is None or admin.id is None:
                log.warning("summary.admin_not_registered")
                return False
            fleet = await uow.bots.fleet_snapshot(
                since=since, until=now, horizon=now + EXPIRY_HORIZON, sample=SAMPLE
            )
            money = await uow.deposits.settled_totals(since=since, until=now)
            summary = Notification.daily_summary(
                admin.id,
                now.astimezone(BUSINESS_TZ).date(),
                {
                    "active": fleet.active,
                    "expiring_soon": fleet.expiring_soon,
                    "ended": fleet.ended,
                    "ended_usernames": " ".join(fleet.ended_usernames),
                    "deposits": money.count,
                    "revenue": money.amount.tiyin,
                },
                now,
            )
            queued = await uow.notifications.add(summary)
            await uow.commit()
        log.info("summary.queued", queued=queued, ended=fleet.ended, deposits=money.count)
        return queued
