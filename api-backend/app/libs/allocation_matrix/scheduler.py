"""BE-7 — asyncio background scheduler for auto-opening monthly allocation periods.

Registered at app startup in app/main.py. The loop is app.core.scheduler.IntervalTask.
No apscheduler dependency. The job checks once a day whether the month is inside
the open window and this month has not been handled yet.

The single-open invariant and label uniqueness are enforced by
AllocationService.create_period: if the prior period is still unconfirmed, or a
period with this label already exists (e.g. after a restart reset the month
tracker), the call raises HTTP 409, which we catch and log — no second open or
duplicate-label period is ever created.
"""

from __future__ import annotations

import asyncio
import calendar
import logging
import os
from datetime import datetime, timezone

from app.core.scheduler import IntervalTask

logger = logging.getLogger(__name__)

TICK_SECONDS = 86_400  # once a day
# Auto-open fires when (last day of month - N) is reached. Default N=9 → e.g.
# opens July 22 for a 31-day July. Override with PC_PERIOD_OPEN_DAYS_BEFORE_END.
_OPEN_DAYS_BEFORE_END = max(0, int(os.getenv("PC_PERIOD_OPEN_DAYS_BEFORE_END", "9")))
_last_month: int | None = None


def should_open() -> bool:
    """True in the end-of-month window when this YYYYMM has not been handled."""
    now = datetime.now(tz=timezone.utc)
    current_month = now.year * 100 + now.month
    days_in_month = calendar.monthrange(now.year, now.month)[1]
    days_left = days_in_month - now.day
    return days_left <= _OPEN_DAYS_BEFORE_END and (_last_month is None or current_month != _last_month)


async def _try_open_period(label: str) -> bool:
    """Attempt to open a new period; skip gracefully if one is already open.

    True when the month is settled (opened, already exists, or 409). False on
    an unexpected error so the next tick retries.
    """
    # Import here to avoid circular imports at module load time.
    from app.core.database import SessionLocal
    from app.libs.allocation_matrix.service import AllocationService

    db = SessionLocal()
    try:
        svc = AllocationService(db)
        # last_month resets on restart, so the month's period may already exist.
        if svc.find_period_by_label(label) is not None:
            logger.info("PC scheduler: skipping — period '%s' already exists", label)
            return True
        svc.create_period(label)
        logger.info("PC scheduler: auto-opened allocation period '%s'", label)
        return True
    except Exception as exc:
        if getattr(exc, "status_code", None) == 409:
            logger.info("PC scheduler: skipping — %s", getattr(exc, "detail", exc))
            return True
        db.rollback()
        logger.exception("PC scheduler: failed to auto-open period '%s'", label)
        return False
    finally:
        db.close()


async def open_period() -> None:
    global _last_month
    now = datetime.now(tz=timezone.utc)
    if await _try_open_period(now.strftime("%Y-%m")):
        _last_month = now.year * 100 + now.month


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="pc_period_scheduler",
        tick=TICK_SECONDS,
        run_condition=should_open,
        work=[open_period],
    )


def start_scheduler() -> asyncio.Task | None:  # type: ignore[type-arg]
    """Register the background task in the running event loop. Call from lifespan."""
    task = make_task().attach()
    if task is not None:
        logger.info(
            "PC scheduler started (tick every %d s), open days before end: %d",
            TICK_SECONDS,
            _OPEN_DAYS_BEFORE_END,
        )
    return task
