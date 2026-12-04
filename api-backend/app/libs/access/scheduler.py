"""Asyncio background scheduler that sweeps expired page-access overrides
(delete + `override.expired` audit row). The loop is
app.core.scheduler.IntervalTask: pure asyncio, no apscheduler dependency.
A tick runs the sweep; unexpected errors are logged and the loop continues.
"""

from __future__ import annotations

import asyncio
import logging

from app.core.scheduler import IntervalTask

logger = logging.getLogger(__name__)

TICK_SECONDS = 86_400  # once a day


async def _override_expiry_job() -> None:
    await make_task()._run()


async def _sweep_expired_overrides() -> None:
    from app.core.database import SessionLocal
    from app.libs.access.service import AccessService

    db = SessionLocal()
    try:
        count = AccessService(db).expire_overrides()
        if count > 0:
            logger.info("Access override scheduler: expired %d override(s)", count)
    finally:
        db.close()


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="access_override_expiry_scheduler",
        tick=TICK_SECONDS,
        work=[_sweep_expired_overrides],
    )


def start_scheduler() -> asyncio.Task:  # type: ignore[type-arg]
    task = make_task().attach()
    assert task is not None
    logger.info("Access override expiry scheduler started (tick every %d s)", TICK_SECONDS)
    return task
