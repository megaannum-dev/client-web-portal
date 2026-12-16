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
from datetime import date, timedelta

logger = logging.getLogger(__name__)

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



