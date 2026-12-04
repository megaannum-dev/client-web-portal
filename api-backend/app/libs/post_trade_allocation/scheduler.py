"""Post-trade allocation scheduler — BE-8.

Env-gated weekday auto-run. The loop is app.core.scheduler.IntervalTask.
The task starts when any ingest or document gate is on. Each step checks its
own flag: trade-confirm ingest, activity ingest, the post-trade allocation
document, then ib_difference. A non-trade date in America/New_York (weekend
or us_holiday.json) never fires. This scheduler is the only trigger of the
daily post_trade_allocation document (the manual run route was removed).
"""

from __future__ import annotations

import asyncio
import logging
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.crm_contract import US_HOLIDAYS
from app.core.scheduler import IntervalTask

logger = logging.getLogger(__name__)

_TICK_SECONDS = 60  # check every minute for the target HH:MM


def _env_bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in ("1", "true", "yes")


PTA_SCHEDULER_ENABLED = _env_bool("PTA_SCHEDULER_ENABLED", True)
IB_INGEST_ENABLED = _env_bool("IB_INGEST_ENABLED", True)
ALLOCATION_INGEST_ENABLED = _env_bool("ALLOCATION_INGEST_ENABLED", True)  # Activity Flex archive
IB_DIFFERENCE_ENABLED = _env_bool("IB_DIFFERENCE_ENABLED", True)  # ib_difference rows after the PTA run
PTA_SCHEDULER_TIME = os.getenv("PTA_SCHEDULER_TIME", "18:00")
PTA_SCHEDULER_TZ = os.getenv("PTA_SCHEDULER_TZ", "America/New_York")
PTA_SCHEDULER_DAYS = {
    d.strip().upper() for d in os.getenv("PTA_SCHEDULER_DAYS", "MON,TUE,WED,THU,FRI").split(",")
}
_WEEKDAY_TOKENS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
_TARGET_H, _TARGET_M = (int(x) for x in PTA_SCHEDULER_TIME.split(":"))


def _should_fire(now: datetime, fired_today: str | None) -> bool:
    """True when `now` is on an enabled weekday at/after the target time and
    that day hasn't fired yet.

    Catch-up, not exact-minute match: the old condition required
    `now.minute == target_m`, but the tick loop does `sleep(60)` and only
    THEN checks, so each tick's phase drifts by however long that tick's own
    work took. Once a job runs long inside a tick (e.g. a tens-of-seconds
    ingest), a later tick can land at 19:01 having skipped 18:00 entirely --
    missing the target minute for the rest of the day. A process restart just
    after the target minute has the same problem. `>=` fixes both: any tick
    from the target time onward fires, and `fired_today` still guards against
    firing twice.

    Consequence to note: with catch-up semantics, a process that starts at
    23:00 on an enabled weekday fires immediately for that day (better late
    than skipped -- this is intended), but the `fired_today` guard stops it
    firing again on the next tick.

    ponytail: `fired_today` is in-memory, so a restart after the target time
    re-fires for a day that already ran -- catch-up makes that more likely
    than the old exact-minute condition did. Harmless today (the ingest is
    idempotent, and the allocation run finds no unallocated orders and writes
    an EMPTY run), so the cost is a spare run row. Persist the last fired day
    if that ever matters.
    """
    et = now.astimezone(_ET)
    # Weekend and US holiday are non-trade dates in Eastern Time. The
    # weekday allow-list cannot put one of those dates back on.
    if et.weekday() >= 5 or et.date() in US_HOLIDAYS:
        return False
    today_token = _WEEKDAY_TOKENS[now.weekday()]
    today_str = now.strftime("%Y-%m-%d")
    if today_token not in PTA_SCHEDULER_DAYS or fired_today == today_str:
        return False
    return (now.hour, now.minute) >= (_TARGET_H, _TARGET_M)


def _ingest_days(today: date, failed: set[date] = frozenset(), archived=None) -> list[date]:  # type: ignore[no-untyped-def]
    """Weekdays with no archived statement, from the newest archived date
    (exclusive) through `today`, oldest first -- plus `today` itself
    unconditionally, so an amended statement overwrites the archived file
    (`save_at` is `os.replace`: atomic and idempotent). Weekends are never
    gap-filled (D2: expected sessions are weekdays only).

    Replaces the old fixed 3-day window. That window covered three
    overlapping cases; a gap fill turns out to subsume it: (a) a missed
    tick/restart and (b) a transient IB 5xx are both better served by
    gap-filling, which has no 3-day horizon -- a gap however old is still
    picked up. (c) IB amending confirms overnight was never actually
    served by re-ingesting a day already on disk: `flex_import.load`
    dedups, so a stale pre-amendment row survives a re-ingest regardless.
    The only real benefit of revisiting an already-archived day is
    refreshing the archived XML itself, which the unconditional `today`
    re-fetch below preserves.

    `failed` (trading days with no PTA document yet) are added too, however
    old, when their statement file is missing: with no file the generator had
    nothing to build from, so fetching it is what lets the run that follows
    succeed. A day that already has a file needs no fetch -- the run retries
    it by itself. Days older than 365 days are skipped: IB Flex cannot serve
    them.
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
    # ponytail: 365 days is IB Flex's lookback as we understand it (unverified); older FAILED dates
    # would just fail the download every night. Make it a setting if IB's
    # limit ever changes.
    horizon = today - timedelta(days=365)
    gap += (d for d in failed if d not in have and horizon <= d < today)
    return sorted({*gap, today})


_ET = ZoneInfo("America/New_York")
# Set only after a tick's work returns, so a failed tick fires again.
_fired_today: str | None = None
_armed_day: str | None = None


def _due() -> bool:
    """Module-level run_condition: clock, weekday allow-list, and the ET trade date."""
    global _armed_day
    now = datetime.now(tz=ZoneInfo(PTA_SCHEDULER_TZ))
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


async def _ingest_window(today: date) -> None:
    """Ingest the gap-filled catch-up days (see `_ingest_days`), oldest
    first, each day in its own try/except so one bad day doesn't stop the
    others -- and so an ingest failure never blocks the allocation run that
    follows."""
    from app.core.flex_query import FlexUnavailable
    from app.core.ib_ingest import IngestFailed, MarketStillOpen, ingest_day

    for day in _ingest_days(today, _missing_document_days()):
        try:
            # Synchronous HTTP download + full XML parse + batched inserts --
            # off the event loop or it blocks every API request and the
            # container healthcheck for the whole duration.
            await asyncio.to_thread(ingest_day, day)
        except MarketStillOpen:
            # Operator moved the schedule earlier than market close -- not a
            # bug, nothing to fix.
            logger.info("PTA scheduler: %s not ingested — market still open", day)
        except FlexUnavailable:
            logger.warning("PTA scheduler: IB Flex unavailable for %s", day, exc_info=True)
        except IngestFailed:
            logger.error("PTA scheduler: ingest failed for %s", day, exc_info=True)
        except Exception:
            logger.exception("PTA scheduler: unexpected error ingesting %s", day)


async def _ingest_activity_window(today: date) -> None:
    """Archive the daily Activity Flex statement for every gap day, same
    per-day isolation as `_ingest_window`. A failed day leaves no file, so
    the next session's gap fill retries it."""
    from app.core.flex_activity import (
        ActivityParseError,
        archived_activity_days,
        ingest_activity_day,
    )
    from app.core.crm_contract import US_HOLIDAYS
    from app.core.flex_query import FlexUnavailable
    from app.core.ib_ingest import IngestFailed, MarketStillOpen

    # Backstop, like _missing_document_days for trade-confirm: a day that failed
    # while a LATER day succeeded sits behind the newest archived day, where the
    # gap fill never looks. Every weekday since the first archived day with no
    # file is handed in as `failed`, so it is retried each session until it lands.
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
            logger.info("PTA scheduler: %s activity not ingested — market still open", day)
        except FlexUnavailable:
            logger.warning("PTA scheduler: IB activity Flex unavailable for %s", day, exc_info=True)
        except (IngestFailed, ActivityParseError):
            logger.error("PTA scheduler: activity ingest failed for %s", day, exc_info=True)
        except Exception:
            logger.exception("PTA scheduler: unexpected error ingesting activity %s", day)


def _missing_document_days() -> set[date]:
    """Trading days after the earliest stored document and before today (NY)
    that have no document, within the 365-day horizon. No documents at all ->
    none (never re-fetch a year of pre-go-live days). Never raises: a DB
    hiccup here must not stop the regular ingest, it just skips the re-fetch
    this tick."""
    from app.core.database import SessionLocal
    from app.libs.post_trade_allocation.contract import US_HOLIDAYS
    from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository

    db = SessionLocal()
    try:
        repo = PostTradeAllocationRepository(db)
        first = repo.earliest_document_date()
        if first is None:
            return set()
        today = datetime.now(tz=ZoneInfo(PTA_SCHEDULER_TZ)).date()
        start = max(first + timedelta(days=1), today - timedelta(days=365))
        have = repo.document_dates(start, today)
        out: set[date] = set()
        d = start
        while d < today:
            if d.weekday() < 5 and d not in US_HOLIDAYS and d not in have:
                out.add(d)
            d += timedelta(days=1)
        return out
    except Exception:
        logger.exception("PTA scheduler: could not read missing documents; skipping their re-fetch")
        return set()
    finally:
        db.close()


async def _run_scheduled() -> None:
    # Ingest strictly before the document run opens its DB session, so the
    # run's REPEATABLE READ snapshot never opens in front of the ingest's commit.
    tz = ZoneInfo(PTA_SCHEDULER_TZ)
    if IB_INGEST_ENABLED:
        await _ingest_window(datetime.now(tz=tz).date())
    if ALLOCATION_INGEST_ENABLED:
        await _ingest_activity_window(datetime.now(tz=tz).date())

    if not PTA_SCHEDULER_ENABLED:
        logger.info("PTA scheduler: document run skipped (PTA_SCHEDULER_ENABLED=false)")
    else:
        await _run_documents()

    if IB_DIFFERENCE_ENABLED:
        await _run_differences()


async def _run_documents() -> None:
    from app.core.database import SessionLocal
    from app.libs.post_trade_allocation.service import PostTradeAllocationService

    db = SessionLocal()
    try:
        # Synchronous service call -- off the event loop, same reason as the
        # ingest above.
        generated = await asyncio.to_thread(PostTradeAllocationService(db).run)
        if not generated:
            logger.info("PTA scheduler: nothing to generate (every trading day up to the anchor has a document)")
        else:
            logger.info(
                "PTA scheduler: run completed (%s)",
                ", ".join(f"{d} v{v}" for d, v in generated),
            )
    except Exception:
        db.rollback()
        logger.exception("PTA scheduler: run failed")
    finally:
        db.close()


async def _run_differences() -> None:
    """Check the new bookings against PC's rows: writes the day's ib_difference rows."""
    from app.core.database import SessionLocal
    from app.libs.reconciliation.report import generate_differences

    db = SessionLocal()
    try:
        written = await asyncio.to_thread(generate_differences, db)
        logger.info("ib_difference: %s row(s) written (%s)", len(written), ", ".join(f"{d} #{i}" for d, i in written))
    except Exception:
        db.rollback()
        logger.exception("ib_difference: run failed")
    finally:
        db.close()


def _gates_open() -> bool:
    """True when any ingest or document gate would do work on a fire."""
    return bool(
        IB_INGEST_ENABLED
        or ALLOCATION_INGEST_ENABLED
        or PTA_SCHEDULER_ENABLED
        or IB_DIFFERENCE_ENABLED
    )


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="pta_scheduler",
        tick=_TICK_SECONDS,
        run_condition=_due,
        work=[_tick],
        start=_gates_open,
    )


def start_scheduler() -> asyncio.Task | None:  # type: ignore[type-arg]
    """Registered from app/main.py lifespan. Starts when any ingest or document
    gate is on; returns None only when all of them are false. Disabling the
    document run never stops ingestion or the difference check."""
    if not _gates_open():
        logger.info("PTA scheduler disabled (all of its gates are false)")
        return None
    task = make_task().attach()
    logger.info(
        "PTA scheduler started: %s %s on %s (ingest=%s, document=%s, difference=%s)",
        PTA_SCHEDULER_TIME,
        PTA_SCHEDULER_TZ,
        sorted(PTA_SCHEDULER_DAYS),
        IB_INGEST_ENABLED,
        PTA_SCHEDULER_ENABLED,
        IB_DIFFERENCE_ENABLED,
    )
    return task
