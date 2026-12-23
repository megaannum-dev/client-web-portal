"""Dedicated HKT reconciliation scheduler for ib_difference generation.

Pure DB scheduler: zero network or IB Flex imports/calls. Runs every 60 seconds:
- At or after each configured local HH:MM slot (once per day per slot, catch-up
  semantics), invokes generate_differences(..., repatch_only=False).
- On all other ticks, invokes generate_differences(..., repatch_only=True).
A scheduled slot is marked fired only after generate_differences returns without
raising, so failures retry on the next tick.
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.core.scheduler import IntervalTask, env_bool

logger = logging.getLogger(__name__)

_TICK_SECONDS = 60

RECONCILE_SCHEDULER_ENABLED = env_bool(
    "RECONCILE_SCHEDULER_ENABLED",
    env_bool("IB_DIFFERENCE_ENABLED", True),
)
RECONCILE_SCHEDULER_TZ = os.getenv("RECONCILE_SCHEDULER_TZ", "Asia/Hong_Kong")
RECONCILE_SCHEDULER_TIMES = os.getenv("RECONCILE_SCHEDULER_TIMES", "20:15")

_ET = ZoneInfo("America/New_York")
_fired_slots: set[tuple[str, tuple[int, int]]] = set()


def parse_times(raw: str) -> list[tuple[int, int]]:
    """Parse comma-separated HH:MM entries into a sorted, unique list of (hour, minute)."""
    slots: set[tuple[int, int]] = set()
    for item in raw.split(","):
        token = item.strip()
        if not token:
            continue
        parts = token.split(":")
        if len(parts) != 2:
            raise ValueError(f"Invalid HH:MM time slot: {token!r}")
        hour, minute = int(parts[0]), int(parts[1])
        if not (0 <= hour <= 23 and 0 <= minute <= 59):
            raise ValueError(f"Time slot out of range: {token!r}")
        slots.add((hour, minute))
    return sorted(slots)


def _prune_fired_slots(today_str: str) -> None:
    """Drop entries from previous dates so _fired_slots stays bounded."""
    stale = [entry for entry in _fired_slots if entry[0] != today_str]
    for entry in stale:
        _fired_slots.discard(entry)


def _due_scheduled_slots(now_local: datetime) -> list[tuple[int, int]]:
    """Return configured slots due at or before now_local that have not fired today."""
    today_str = now_local.strftime("%Y-%m-%d")
    _prune_fired_slots(today_str)
    current = (now_local.hour, now_local.minute)
    return [
        slot
        for slot in parse_times(RECONCILE_SCHEDULER_TIMES)
        if slot <= current and (today_str, slot) not in _fired_slots
    ]


async def _run_tick(now_utc: datetime | None = None) -> None:
    """Execute one reconciliation tick: full run when a slot is due, otherwise repatch-only."""
    from app.core.database import SessionLocal
    from app.libs.reconciliation.report import generate_differences

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_local = now.astimezone(ZoneInfo(RECONCILE_SCHEDULER_TZ))
    now_et = now.astimezone(_ET)
    today_str = now_local.strftime("%Y-%m-%d")
    due = _due_scheduled_slots(now_local)
    repatch_only = not due

    db = SessionLocal()
    try:
        written = await asyncio.to_thread(
            generate_differences,
            db,
            now_et=now_et,
            repatch_only=repatch_only,
        )
        if due:
            for slot in due:
                _fired_slots.add((today_str, slot))
        mode = "full" if due else "repatch_only"
        if written:
            logger.info(
                "reconcile_scheduler (%s): %s row(s) written (%s)",
                mode,
                len(written),
                ", ".join(f"{d} #{i}" for d, i in written),
            )
        else:
            logger.debug("reconcile_scheduler (%s): nothing written", mode)
    except Exception:
        db.rollback()
        logger.exception("reconcile_scheduler: tick failed (due=%s)", due)
    finally:
        db.close()


def _gates_open() -> bool:
    return bool(RECONCILE_SCHEDULER_ENABLED)


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="reconcile_scheduler",
        tick=_TICK_SECONDS,
        work=[_run_tick],
        start=_gates_open,
    )


def start_scheduler() -> asyncio.Task | None:  # type: ignore[type-arg]
    """Registered from app/main.py lifespan. Returns None when disabled."""
    if not _gates_open():
        logger.info("reconcile_scheduler disabled (RECONCILE_SCHEDULER_ENABLED=false)")
        return None
    task = make_task().attach()
    logger.info(
        "reconcile_scheduler started: tz=%s times=%s",
        RECONCILE_SCHEDULER_TZ,
        RECONCILE_SCHEDULER_TIMES,
    )
    return task
