"""Pre-trade Activity Flex ("AF") scheduler.

Env-gated weekday auto-run in HKT (default 17:00 Asia/Hong_Kong) to archive the
daily IB Activity Flex statement before the 17:00 HKT allocation draft opens.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.crm_contract import US_HOLIDAYS
from app.core.scheduler import IntervalTask, env_bool, ingest_days as _ingest_days

logger = logging.getLogger(__name__)

_TICK_SECONDS = 60

ALLOCATION_INGEST_ENABLED = env_bool("ALLOCATION_INGEST_ENABLED", True)
ALLOCATION_SCHEDULER_TIME = os.getenv("ALLOCATION_SCHEDULER_TIME", "17:00")
ALLOCATION_SCHEDULER_TZ = os.getenv("ALLOCATION_SCHEDULER_TZ", "Asia/Hong_Kong")
ALLOCATION_SCHEDULER_DAYS = {
    d.strip().upper()
    for d in os.getenv("ALLOCATION_SCHEDULER_DAYS", "MON,TUE,WED,THU,FRI").split(",")
}
_WEEKDAY_TOKENS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
_ET = ZoneInfo("America/New_York")

# Set only after a tick's work returns, so a failed tick fires again.
_fired_today: str | None = None
_armed_day: str | None = None


def _target_hm() -> tuple[int, int]:
    """Parse ALLOCATION_SCHEDULER_TIME at call time so test monkeypatches apply."""
    h, m = ALLOCATION_SCHEDULER_TIME.split(":")
    return int(h), int(m)


def _should_fire(now: datetime, fired_today: str | None) -> bool:
    """True when `now` is on an enabled trading weekday at/after target time and hasn't fired today."""
    if now.date().weekday() >= 5 or now.date() in US_HOLIDAYS:
        return False
    today_token = _WEEKDAY_TOKENS[now.weekday()]
    today_str = now.strftime("%Y-%m-%d")
    if today_token not in ALLOCATION_SCHEDULER_DAYS or fired_today == today_str:
        return False
    return (now.hour, now.minute) >= _target_hm()


def _due() -> bool:
    """Module-level run_condition: clock, weekday allow-list, and US holiday check."""
    global _armed_day
    now = datetime.now(tz=ZoneInfo(ALLOCATION_SCHEDULER_TZ))
    if not _should_fire(now, _fired_today):
        return False
    _armed_day = now.strftime("%Y-%m-%d")
    return True


async def _tick() -> None:
    global _fired_today
    await _run_scheduled()
    _fired_today = _armed_day


async def _scheduled_job() -> None:
    """Test seam: run this job's interval loop until cancelled."""
    global _fired_today
    _fired_today = None
    await make_task()._run()


async def _ingest_activity_window(today: date) -> None:
    """Archive the daily Activity Flex statement for every gap day, with per-day isolation."""
    from app.core.flex_activity import (
        ActivityParseError,
        archived_activity_days,
        ingest_activity_day,
    )
    from app.core.flex_query import (
        FlexRateLimited,
        FlexUnavailable,
        rate_limit_remaining_seconds,
    )
    from app.core.ib_ingest import IngestFailed, MarketStillOpen

    remaining = rate_limit_remaining_seconds()
    if remaining > 0:
        logger.info(
            "Allocation scheduler: paused for IB Flex rate-limit cooldown (%ds remaining)",
            int(remaining),
        )
        return

    # Backstop: retry any missing trading weekday since the earliest archived day.
    have = archived_activity_days()
    missing: set[date] = set()
    if have:
        d = min(have)
        while d < today:
            if d.weekday() < 5 and d not in US_HOLIDAYS and d not in have:
                missing.add(d)
            d += timedelta(days=1)

    for day in _ingest_days(today, missing, archived=archived_activity_days):
        try:
            await asyncio.to_thread(ingest_activity_day, day)
        except MarketStillOpen:
            logger.info("Allocation scheduler: %s activity not ingested — market still open", day)
        except FlexRateLimited as exc:
            logger.warning(
                "Allocation scheduler: hit IB Flex cooldown error on %s (%s); pausing pulls for %ds",
                day,
                exc,
                int(exc.retry_after_seconds or 600),
            )
            break
        except FlexUnavailable:
            logger.warning(
                "Allocation scheduler: IB activity Flex unavailable for %s", day, exc_info=True
            )
        except (IngestFailed, ActivityParseError):
            logger.error("Allocation scheduler: activity ingest failed for %s", day, exc_info=True)
        except Exception:
            logger.exception("Allocation scheduler: unexpected error ingesting activity %s", day)


async def _run_scheduled() -> None:
    if ALLOCATION_INGEST_ENABLED:
        await _ingest_activity_window(datetime.now(tz=_ET).date())


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="allocation_ingest_scheduler",
        tick=_TICK_SECONDS,
        run_condition=_due,
        work=[_tick],
        start=lambda: ALLOCATION_INGEST_ENABLED,
    )


def start_scheduler() -> asyncio.Task | None:  # type: ignore[type-arg]
    """Registered from app/main.py lifespan. Returns None when ALLOCATION_INGEST_ENABLED is false."""
    if not ALLOCATION_INGEST_ENABLED:
        logger.info("Allocation scheduler disabled (ALLOCATION_INGEST_ENABLED=false)")
        return None
    task = make_task().attach()
    logger.info(
        "Allocation scheduler started: %s %s on %s",
        ALLOCATION_SCHEDULER_TIME,
        ALLOCATION_SCHEDULER_TZ,
        sorted(ALLOCATION_SCHEDULER_DAYS),
    )
    return task
