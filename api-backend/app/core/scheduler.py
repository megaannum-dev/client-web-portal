"""One asyncio interval loop for the process schedulers.

Lifespan constructs an IntervalTask per job and cancels the task on shutdown.
The loop sleeps first, then checks run_condition, then runs work in order.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from collections.abc import Callable

logger = logging.getLogger(__name__)

Work = Callable[[], object]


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



