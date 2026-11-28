"""The worker schedules every background job and can build each one from the container."""

from __future__ import annotations

from typing import TYPE_CHECKING

from ebuilder.application.notifications.deliver import DeliverNotifications
from ebuilder.application.payments.maintenance import ExpireStaleDeposits
from ebuilder.di import build_container
from ebuilder.entrypoints.worker import WorkerSettings

if TYPE_CHECKING:
    from ebuilder.config import Settings


def test_jobs_are_scheduled_without_overlap() -> None:
    jobs = {job.name: job for job in WorkerSettings.cron_jobs}
    assert {"cron:deliver_notifications", "cron:expire_deposits"} <= jobs.keys()
    assert all(job.unique for job in jobs.values())
    assert jobs["cron:deliver_notifications"].second == set(range(0, 60, 5))


async def test_jobs_resolve_from_the_container(settings: Settings) -> None:
    container = build_container(settings)
    try:
        async with container() as request:
            assert isinstance(await request.get(DeliverNotifications), DeliverNotifications)
            assert isinstance(await request.get(ExpireStaleDeposits), ExpireStaleDeposits)
    finally:
        await container.close()
