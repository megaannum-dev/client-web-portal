"""One asyncio interval loop for the process schedulers.

Lifespan constructs an IntervalTask per job and cancels the task on shutdown.
The loop sleeps first, then checks run_condition, then runs work in order.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
import os
from collections.abc import Callable
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from app.core.crm_contract import US_HOLIDAYS

logger = logging.getLogger(__name__)

_ET = ZoneInfo("America/New_York")

Work = Callable[[], object]


def env_bool(name: str, default: bool) -> bool:
    """Read a boolean environment variable with a fallback default."""
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes")


def ingest_days(
    today: date,
    failed: set[date] = frozenset(),
    archived: Callable[[], list[date]] | None = None,
) -> list[date]:
    """Weekdays with no archived statement, from the newest archived date
    (exclusive) through `today`, oldest first -- plus `today` itself
    unconditionally, plus any `failed` dates within 365 days missing from
    the archive.
    """
    if archived is None:  # default: the trade-confirm archive; activity passes its own lister
        from app.core.ib_ingest import archived_days as archived

    days = archived()  # [] on a fresh install -- max([]) would raise
    start = max(days) if days else today
    have = set(days)

    gap: list[date] = []
    d = start + timedelta(days=1)
    while d < today:
        if d.weekday() < 5 and d not in have:  # Mon-Fri
            gap.append(d)
        d += timedelta(days=1)
    horizon = today - timedelta(days=365)
    gap += (d for d in failed if d not in have and horizon <= d < today)
    return sorted({*gap, today})


def lookback_floor(today_et: date, period: str) -> date:
    """Start date (inclusive) of the calendar lookback period containing `today_et`."""
    if period == "week":
        return today_et - timedelta(days=today_et.weekday())
    if period == "month":
        return today_et.replace(day=1)
    if period == "quarter":
        quarter_start_month = ((today_et.month - 1) // 3) * 3 + 1
        return date(today_et.year, quarter_start_month, 1)
    if period == "year":
        return date(today_et.year, 1, 1)
    raise ValueError(f"Unsupported lookback period: {period!r}")


def previous_trading_day(
    day: date,
    holidays: frozenset[date] = US_HOLIDAYS,
) -> date:
    """Most recent weekday strictly before `day` that is not in `holidays`."""
    d = day - timedelta(days=1)
    while d.weekday() >= 5 or d in holidays:
        d -= timedelta(days=1)
    return d


def closed_through(
    now_et: datetime,
    after_market: time,
    holidays: frozenset[date] = US_HOLIDAYS,
) -> date:
    """Latest US trading day whose session has closed as of `now_et`."""
    et = now_et.astimezone(_ET)
    today = et.date()
    if today.weekday() < 5 and today not in holidays and et.time() >= after_market:
        return today
    return previous_trading_day(today, holidays)


def active_window(
    now_et: datetime,
    period: str,
    after_market: time,
    anchor_override: date | None = None,
    holidays: frozenset[date] = US_HOLIDAYS,
) -> list[date]:
    """Sorted US trading days in the active lookback window through the ceiling date."""
    ceiling = (
        anchor_override
        if anchor_override is not None
        else closed_through(now_et, after_market, holidays)
    )
    floor_ref = ceiling if anchor_override is not None else now_et.astimezone(_ET).date()
    floor = lookback_floor(floor_ref, period)
    if floor > ceiling:
        return []
    days: list[date] = []
    d = floor
    while d <= ceiling:
        if d.weekday() < 5 and d not in holidays:
            days.append(d)
        d += timedelta(days=1)
    return days


class IntervalTask:
    def __init__(
        self,
        task_name: str,
        tick: int,
        work: list[Work],
        run_condition: Callable[[], bool] | None = None,
        start: Callable[[], bool] | None = None,
    ) -> None:
        self.task_name = task_name
        self.tick = tick
        self.work = work
        self.run_condition = run_condition
        self._start = start

    def attach(self) -> asyncio.Task | None:  # type: ignore[type-arg]
        """Register the loop on the running event loop. None when start() is false."""
        if self._start is not None and not self._start():
            logger.info("%s not started", self.task_name)
            return None
        task = asyncio.create_task(self._run(), name=self.task_name)
        logger.info("%s started (tick every %d s)", self.task_name, self.tick)
        return task

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self.tick)
            try:
                if self.run_condition is not None and not self.run_condition():
                    continue
                for fn in self.work:
                    if inspect.iscoroutinefunction(fn):
                        await fn()
                    else:
                        await asyncio.to_thread(fn)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("%s: unexpected error in tick", self.task_name)



