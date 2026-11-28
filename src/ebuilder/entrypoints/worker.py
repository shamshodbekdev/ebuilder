"""Background worker (``ebuilder-worker``): scheduled billing jobs on arq + Redis.

Scheduled work lives here rather than in request handlers, so it runs on time whether or not
anyone is using the bot. The competitors ran it as "if current minute == 00:00" inside the
webhook (ANALYSIS.md §2.4).
"""

from __future__ import annotations

from typing import Any, ClassVar

from arq import cron, run_worker
from arq.connections import RedisSettings

from ebuilder.application.bots.expiry import SuspendExpiredBots
from ebuilder.application.notifications.daily_summary import QueueDailySummary
from ebuilder.application.notifications.deliver import DeliverNotifications
from ebuilder.application.payments.maintenance import (
    ExpireStaleDeposits,
    ReconcileCheckoutDeposits,
)
from ebuilder.config import LogFormat, Settings
from ebuilder.di import build_container
from ebuilder.infrastructure.observability.logging import configure_logging


async def reconcile_checkout(ctx: dict[str, Any]) -> None:
    settings: Settings = ctx["settings"]
    if settings.checkout is None:
        return
    async with ctx["container"]() as request:
        job = await request.get(ReconcileCheckoutDeposits)
        await job()


async def expire_deposits(ctx: dict[str, Any]) -> None:
    async with ctx["container"]() as request:
        job = await request.get(ExpireStaleDeposits)
        await job()


async def deliver_notifications(ctx: dict[str, Any]) -> None:
    async with ctx["container"]() as request:
        job = await request.get(DeliverNotifications)
        await job()


async def suspend_expired_bots(ctx: dict[str, Any]) -> None:
    async with ctx["container"]() as request:
        job = await request.get(SuspendExpiredBots)
        await job()


async def daily_summary(ctx: dict[str, Any]) -> None:
    async with ctx["container"]() as request:
        job = await request.get(QueueDailySummary)
        await job()


async def startup(ctx: dict[str, Any]) -> None:
    settings = Settings()
    ctx["settings"] = settings
    ctx["container"] = build_container(settings)


async def shutdown(ctx: dict[str, Any]) -> None:
    await ctx["container"].close()


class WorkerSettings:
    functions: ClassVar[list[Any]] = []
    cron_jobs: ClassVar[list[Any]] = [
        # unique=True: never run two overlapping copies of the same job.
        cron(reconcile_checkout, second={0}, unique=True, timeout=55),
        # Every 5 s: "balance credited" arrives within seconds of the payment.
        cron(deliver_notifications, second=set(range(0, 60, 5)), unique=True, timeout=30),
        cron(suspend_expired_bots, second={15}, unique=True, timeout=55),
        # 04:00 UTC is 09:00 in Tashkent.
        cron(daily_summary, hour={4}, minute={0}, second={0}, unique=True, timeout=60),
        cron(expire_deposits, minute=set(range(0, 60, 5)), second={30}, unique=True, timeout=60),
    ]
    on_startup = startup
    on_shutdown = shutdown


def run() -> None:
    settings = Settings()
    # Configure before arq starts so its own startup and job logs are structured too.
    configure_logging(level=settings.app.log_level, json=settings.app.log_format is LogFormat.JSON)
    redis = RedisSettings.from_dsn(settings.redis.url.get_secret_value())
    run_worker(WorkerSettings, redis_settings=redis)  # type: ignore[arg-type]  # arq is untyped
