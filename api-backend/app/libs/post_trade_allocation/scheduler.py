"""Post-trade allocation scheduler — Pull 1, Pull 2, and 60s Archive Watcher.

The loop is `app.core.scheduler.IntervalTask` running every 60 seconds with no
`run_condition` latch:
1. Pull 1 (`_pull1_missing_xmls`): downloads any US trading day in the active
   lookback window missing from the IB Flex archive, retrying failed days after
   `ib_flex_retry_backoff_seconds` (monotonic backoff).
2. Pull 2 (`_pull2_validate_latest`): on/after `PTA_VALIDATION_TIME` in
   `PTA_VALIDATION_TZ` on T+1 (including Saturday for Friday's US session),
   re-downloads `previous_trading_day(now_et.date())` using
   `ib_flex_validation_query_id` with `overwrite_only_if_changed=True` and
   stamps `ib_flex_sync_state.validated_at` on success only.
3. Archive Watcher (`_run_documents`): runs every tick strictly after Pull 1 and
   Pull 2 so newly downloaded or manually dropped/edited XML files are synced
   into the DB and PTA documents immediately.

The reconciliation scheduler lives separately in `app.libs.reconciliation.scheduler`.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time as time_mod
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.core.scheduler import (
    IntervalTask,
    active_window,
    env_bool as _env_bool,
    previous_trading_day,
)

logger = logging.getLogger(__name__)

_TICK_SECONDS = 60

PTA_SCHEDULER_ENABLED = _env_bool("PTA_SCHEDULER_ENABLED", True)
IB_INGEST_ENABLED = _env_bool("IB_INGEST_ENABLED", True)
PTA_VALIDATION_ENABLED = _env_bool("PTA_VALIDATION_ENABLED", True)
PTA_SCHEDULER_TIME = os.getenv("PTA_SCHEDULER_TIME", "07:00")
PTA_SCHEDULER_TZ = os.getenv("PTA_SCHEDULER_TZ", "Asia/Hong_Kong")
PTA_VALIDATION_TIME = os.getenv("PTA_VALIDATION_TIME", "19:30")
PTA_VALIDATION_TZ = os.getenv("PTA_VALIDATION_TZ", "Asia/Hong_Kong")
PTA_SCHEDULER_DAYS = {
    d.strip().upper() for d in os.getenv("PTA_SCHEDULER_DAYS", "MON,TUE,WED,THU,FRI").split(",")
}

_ET = ZoneInfo("America/New_York")

# Per-day monotonic attempt timestamps for retry backoff (in-memory).
_last_pull1_attempt: dict[date, float] = {}
_last_pull2_attempt: dict[date, float] = {}


def _parse_hm(value: str) -> tuple[int, int]:
    """Parse 'HH:MM' into (hour, minute) at call time so monkeypatches apply."""
    h, m = value.split(":", 1)
    return int(h.strip()), int(m.strip())


def _parse_anchor_date(raw: str | None) -> date | None:
    """Parse an optional YYYYMMDD or YYYY-MM-DD anchor override."""
    if not raw or not raw.strip():
        return None
    return datetime.strptime(raw.strip().replace("-", ""), "%Y%m%d").date()


def _validation_window_start_utc(now_utc: datetime) -> datetime:
    """Return today's Pull 2 window start (in `PTA_VALIDATION_TZ`) converted to UTC."""
    val_tz = ZoneInfo(PTA_VALIDATION_TZ)
    now_aware = (
        now_utc.astimezone(timezone.utc)
        if now_utc.tzinfo
        else now_utc.replace(tzinfo=timezone.utc)
    )
    now_val = now_aware.astimezone(val_tz)
    h, m = _parse_hm(PTA_VALIDATION_TIME)
    return datetime.combine(now_val.date(), time(h, m), tzinfo=val_tz).astimezone(timezone.utc)


def _backoff_elapsed(
    last_map: dict[date, float],
    day: date,
    now_mono: float,
    backoff_seconds: int,
) -> bool:
    """True when `day` has never been attempted or its backoff window has elapsed."""
    return now_mono - last_map.get(day, float("-inf")) >= backoff_seconds


async def _pull1_missing_xmls(
    window: list[date],
    now_et: datetime,
    *,
    now_mono: float | None = None,
) -> list[date]:
    """Download every closed trading day in `window` missing from the archive.

    Respects `ib_flex_retry_backoff_seconds` per day and catches all exceptions
    per day so one bad day or IB outage never blocks later days or the Archive
    Watcher.
    """
    from app.core.config import get_settings
    from app.core.flex_query import (
        FlexRateLimited,
        FlexUnavailable,
        rate_limit_remaining_seconds,
    )
    from app.core.ib_ingest import (
        IngestFailed,
        MarketStillOpen,
        archived_days,
        fetch_and_archive_day,
    )

    mono = time_mod.monotonic() if now_mono is None else now_mono
    remaining = rate_limit_remaining_seconds(now_mono=mono)
    if remaining > 0:
        logger.info(
            "PTA scheduler: Pull 1 paused for IB Flex rate-limit cooldown (%ds remaining)",
            int(remaining),
        )
        return []

    have = set(archived_days())
    settings = get_settings()
    backoff = getattr(settings, "ib_flex_retry_backoff_seconds", 900)
    sched_time = getattr(settings, "pta_scheduler_time", time(*_parse_hm(PTA_SCHEDULER_TIME)))
    sched_tz = ZoneInfo(getattr(settings, "pta_scheduler_tz", PTA_SCHEDULER_TZ))
    now_sched = now_et.astimezone(sched_tz)
    attempted: list[date] = []

    for day in window:
        if day == now_et.date() and now_sched.time() < sched_time:
            continue
        if day in have or not _backoff_elapsed(_last_pull1_attempt, day, mono, backoff):
            continue
        _last_pull1_attempt[day] = mono
        attempted.append(day)
        try:
            await asyncio.to_thread(fetch_and_archive_day, day, now=now_et)
            _last_pull1_attempt.pop(day, None)
        except MarketStillOpen:
            logger.info("PTA scheduler: Pull 1 %s not ingested — market still open", day)
        except FlexRateLimited as exc:
            _last_pull1_attempt.pop(day, None)
            logger.warning(
                "PTA scheduler: Pull 1 hit IB Flex cooldown error on %s (%s); resetting pulls for %ds",
                day,
                exc,
                int(exc.retry_after_seconds or 600),
            )
            break
        except FlexUnavailable:
            logger.warning("PTA scheduler: Pull 1 IB Flex unavailable for %s", day, exc_info=True)
        except IngestFailed:
            logger.error("PTA scheduler: Pull 1 ingest failed for %s", day, exc_info=True)
        except Exception:
            logger.exception("PTA scheduler: Pull 1 unexpected error ingesting %s", day)

    return attempted


async def _pull2_validate_latest(
    window: list[date],
    now_utc: datetime,
    now_et: datetime,
    *,
    now_mono: float | None = None,
) -> date | None:
    """Re-fetch `previous_trading_day(now_et.date())` once after T+1 validation time.

    Using `target + 1 day` at `PTA_VALIDATION_TIME` in `PTA_VALIDATION_TZ` means
    Friday's US session validates on Saturday 19:30 HKT (no weekend stall),
    catches up after downtime, and is never re-pulled once `validated_at` is
    stamped on or after that threshold.
    """
    from app.core.config import get_settings
    from app.core.database import SessionLocal
    from app.core.flex_query import (
        FlexRateLimited,
        FlexUnavailable,
        rate_limit_remaining_seconds,
    )
    from app.core.ib_ingest import IngestFailed, MarketStillOpen, fetch_and_archive_day
    from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository

    val_tz = ZoneInfo(PTA_VALIDATION_TZ)
    now_utc_aware = (
        now_utc.astimezone(timezone.utc)
        if now_utc.tzinfo
        else now_utc.replace(tzinfo=timezone.utc)
    )
    target = previous_trading_day(now_et.date())
    if target not in window:
        return None

    h, m = _parse_hm(PTA_VALIDATION_TIME)
    target_val_time = datetime.combine(
        target + timedelta(days=1), time(h, m), tzinfo=val_tz
    ).astimezone(timezone.utc)
    if now_utc_aware < target_val_time:
        return None

    # Read sync state in a short session closed before any network call.
    db = SessionLocal()
    try:
        state = PostTradeAllocationRepository(db).get_sync_state(target)
    except Exception:
        logger.exception("PTA scheduler: Pull 2 could not read sync state for %s", target)
        return None
    finally:
        db.close()

    if state is not None and state.validated_at is not None:
        val_at = (
            state.validated_at.astimezone(timezone.utc)
            if state.validated_at.tzinfo
            else state.validated_at.replace(tzinfo=timezone.utc)
        )
        if val_at >= target_val_time:
            return None

    settings = get_settings()
    backoff = getattr(settings, "ib_flex_retry_backoff_seconds", 900)
    mono = time_mod.monotonic() if now_mono is None else now_mono
    remaining = rate_limit_remaining_seconds(now_mono=mono)
    if remaining > 0:
        logger.info(
            "PTA scheduler: Pull 2 paused for IB Flex rate-limit cooldown (%ds remaining)",
            int(remaining),
        )
        return None
    if not _backoff_elapsed(_last_pull2_attempt, target, mono, backoff):
        return None
    _last_pull2_attempt[target] = mono

    query_id_override = getattr(settings, "ib_flex_validation_query_id", None) or None
    try:
        changed = await asyncio.to_thread(
            fetch_and_archive_day,
            target,
            now=now_et,
            query_id_override=query_id_override,
            overwrite_only_if_changed=True,
        )
    except MarketStillOpen:
        logger.info("PTA scheduler: Pull 2 %s skipped — market still open", target)
        return None
    except FlexRateLimited as exc:
        _last_pull2_attempt.pop(target, None)
        logger.warning(
            "PTA scheduler: Pull 2 hit IB Flex cooldown error on %s (%s); resetting pulls for %ds",
            target,
            exc,
            int(exc.retry_after_seconds or 600),
        )
        return None
    except FlexUnavailable:
        logger.warning("PTA scheduler: Pull 2 IB Flex unavailable for %s", target, exc_info=True)
        return None
    except IngestFailed:
        logger.error("PTA scheduler: Pull 2 failed for %s", target, exc_info=True)
        return None
    except Exception:
        logger.exception("PTA scheduler: Pull 2 unexpected error for %s", target)
        return None

    db = SessionLocal()
    try:
        PostTradeAllocationRepository(db).upsert_sync_state(
            target, validated_at=now_utc_aware.replace(tzinfo=None)
        )
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("PTA scheduler: Pull 2 could not record validated_at for %s", target)
        return None
    finally:
        db.close()

    _last_pull2_attempt.pop(target, None)
    logger.info("PTA scheduler: Pull 2 validated %s (changed=%s)", target, changed)
    return target


async def _run_documents(now_et: datetime) -> None:
    """Archive watcher: sync any new/changed XML in the active window into PTA docs."""
    from app.core.database import SessionLocal
    from app.libs.post_trade_allocation.service import PostTradeAllocationService

    db = SessionLocal()
    try:
        generated = await asyncio.to_thread(PostTradeAllocationService(db).run, now_et=now_et)
        if not generated:
            logger.info(
                "PTA scheduler: nothing to generate (every trading day up to the anchor has a document)"
            )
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


async def _run_scheduled(now_utc: datetime | None = None) -> None:
    """Single 60-second tick: Pull 1 -> Pull 2 -> Archive Watcher."""
    from app.core.config import get_settings

    now = (now_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    now_et = now.astimezone(_ET)
    settings = get_settings()
    window = active_window(
        now_et,
        getattr(settings, "pta_lookback_period", "month"),
        getattr(settings, "ib_after_market", time(18, 0)),
        anchor_override=_parse_anchor_date(getattr(settings, "pta_anchor_date", None)),
    )

    # Pull 1 & Pull 2 strictly before the Archive Watcher opens its DB session,
    # so the run's snapshot never opens in front of any updated XML.
    if IB_INGEST_ENABLED:
        await _pull1_missing_xmls(window, now_et)
        if PTA_VALIDATION_ENABLED:
            await _pull2_validate_latest(window, now, now_et)

    if not PTA_SCHEDULER_ENABLED:
        logger.info("PTA scheduler: document run skipped (PTA_SCHEDULER_ENABLED=false)")
    else:
        await _run_documents(now_et)


def _gates_open() -> bool:
    """True when either ingest or the archive watcher is enabled."""
    return bool(IB_INGEST_ENABLED or PTA_SCHEDULER_ENABLED)


def make_task() -> IntervalTask:
    return IntervalTask(
        task_name="pta_scheduler",
        tick=_TICK_SECONDS,
        work=[_run_scheduled],
        start=_gates_open,
    )


def start_scheduler() -> asyncio.Task | None:  # type: ignore[type-arg]
    """Registered from app/main.py lifespan. Starts when ingest or the archive
    watcher is enabled; returns None only when both are false."""
    if not _gates_open():
        logger.info("PTA scheduler disabled (all of its gates are false)")
        return None
    task = make_task().attach()
    logger.info(
        "PTA scheduler started: tick=%ds, pull1_tz=%s, pull2=%s %s "
        "(ingest=%s, validation=%s, document=%s)",
        _TICK_SECONDS,
        PTA_SCHEDULER_TZ,
        PTA_VALIDATION_TIME,
        PTA_VALIDATION_TZ,
        IB_INGEST_ENABLED,
        PTA_VALIDATION_ENABLED,
        PTA_SCHEDULER_ENABLED,
    )
    return task
