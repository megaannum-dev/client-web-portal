"""Tests for PTA Scheduler Pull 1 (missing XML + backoff), Pull 2 (T+1 19:30 HKT
validation including Saturday for Friday), and Archive Watcher ordering.

Run: .venv/Scripts/python.exe -m pytest -q \
    tests/libs/post_trade_allocation/test_be9_be10_scheduler_catchup_ingest.py
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time, timezone
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import flex_query, ib_ingest
from app.core.database import Base
from app.core.flex_query import FlexRateLimited, FlexUnavailable
from app.libs.post_trade_allocation import scheduler as sched
from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository

_ET = ZoneInfo("America/New_York")
_HKT = ZoneInfo("Asia/Hong_Kong")


@pytest.fixture(autouse=True)
def _reset_backoff_state():
    sched._last_pull1_attempt.clear()
    sched._last_pull2_attempt.clear()
    flex_query.reset_rate_limit_cooldown()
    yield
    sched._last_pull1_attempt.clear()
    sched._last_pull2_attempt.clear()
    flex_query.reset_rate_limit_cooldown()


@pytest.fixture
def db_session_factory(monkeypatch):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    import app.core.database as db_module

    monkeypatch.setattr(db_module, "SessionLocal", Session)
    return Session


def _fake_settings(**overrides):
    defaults = {
        "ib_flex_retry_backoff_seconds": 900,
        "ib_flex_validation_query_id": "VAL-QID-99",
        "pta_lookback_period": "month",
        "ib_after_market": time(18, 0),
        "pta_anchor_date": None,
    }
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def test_pta_scheduler_does_not_host_activity_ingest():
    assert not hasattr(sched, "ALLOCATION_INGEST_ENABLED")
    assert not hasattr(sched, "_ingest_activity_window")


def test_parse_helpers():
    assert sched._parse_hm("19:30") == (19, 30)
    assert sched._parse_hm(" 06:05 ") == (6, 5)
    assert sched._parse_anchor_date(None) is None
    assert sched._parse_anchor_date("  ") is None
    assert sched._parse_anchor_date("20260605") == date(2026, 6, 5)
    assert sched._parse_anchor_date("2026-06-05") == date(2026, 6, 5)


def test_validation_window_start_utc(monkeypatch):
    monkeypatch.setattr(sched, "PTA_VALIDATION_TIME", "19:30")
    monkeypatch.setattr(sched, "PTA_VALIDATION_TZ", "Asia/Hong_Kong")
    # 2026-06-06 10:00 HKT is 02:00 UTC; 19:30 HKT is 11:30 UTC.
    now_utc = datetime(2026, 6, 6, 2, 0, tzinfo=timezone.utc)
    assert sched._validation_window_start_utc(now_utc) == datetime(
        2026, 6, 6, 11, 30, tzinfo=timezone.utc
    )


# --- Pull 1: missing XMLs + monotonic backoff ---------------------------------


def test_pull1_skips_archived_days_and_retries_only_after_backoff(monkeypatch):
    day_done = date(2026, 6, 1)
    day_miss = date(2026, 6, 2)
    window = [day_done, day_miss]
    now_et = datetime(2026, 6, 2, 19, 30, tzinfo=_ET)  # 2026-06-03 07:30 HKT (>= 07:00 HKT)

    calls: list[date] = []
    should_fail = True

    monkeypatch.setattr("app.core.config.get_settings", lambda: _fake_settings(ib_flex_retry_backoff_seconds=900))
    monkeypatch.setattr(ib_ingest, "archived_days", lambda: [day_done])

    def _fake_fetch(day, *, now=None, query_id_override=None, overwrite_only_if_changed=False):
        calls.append(day)
        if should_fail:
            raise FlexUnavailable("IB down")
        return True

    monkeypatch.setattr(ib_ingest, "fetch_and_archive_day", _fake_fetch)

    # First attempt at t=1000 fails.
    res1 = asyncio.run(sched._pull1_missing_xmls(window, now_et, now_mono=1000.0))
    assert res1 == [day_miss]
    assert calls == [day_miss]

    # Within backoff window (t=1899 < 1000+900): skipped.
    res2 = asyncio.run(sched._pull1_missing_xmls(window, now_et, now_mono=1899.0))
    assert res2 == []
    assert calls == [day_miss]

    # Once backoff elapses (t=1900): retried and succeeds, clearing backoff entry.
    should_fail = False
    res3 = asyncio.run(sched._pull1_missing_xmls(window, now_et, now_mono=1900.0))
    assert res3 == [day_miss]
    assert calls == [day_miss, day_miss]
    assert day_miss not in sched._last_pull1_attempt


# --- Pull 2: T+1 validation window (incl. Saturday for Friday) ----------------


def test_pull2_waits_until_validation_time_on_t_plus_1(monkeypatch, db_session_factory):
    # 2026-06-08 is Monday, 2026-06-09 is Tuesday.
    monday = date(2026, 6, 8)
    window = [monday]

    monkeypatch.setattr(sched, "PTA_VALIDATION_TIME", "19:30")
    monkeypatch.setattr(sched, "PTA_VALIDATION_TZ", "Asia/Hong_Kong")
    monkeypatch.setattr("app.core.config.get_settings", lambda: _fake_settings())

    calls = []
    monkeypatch.setattr(
        ib_ingest,
        "fetch_and_archive_day",
        lambda *a, **kw: calls.append((a, kw)) or True,
    )

    # Tuesday 19:29 HKT -> too early.
    before = datetime(2026, 6, 9, 19, 29, tzinfo=_HKT)
    res = asyncio.run(
        sched._pull2_validate_latest(
            window, before.astimezone(timezone.utc), before.astimezone(_ET), now_mono=100.0
        )
    )
    assert res is None
    assert calls == []


def test_pull2_fires_on_saturday_hkt_for_friday_and_stamps_validated_at(
    monkeypatch, db_session_factory
):
    # 2026-06-05 is Friday; Saturday 2026-06-06 19:30 HKT = 07:30 ET Saturday.
    friday = date(2026, 6, 5)
    window = [date(2026, 6, 4), friday]

    monkeypatch.setattr(sched, "PTA_VALIDATION_TIME", "19:30")
    monkeypatch.setattr(sched, "PTA_VALIDATION_TZ", "Asia/Hong_Kong")
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: _fake_settings(ib_flex_validation_query_id="VAL-QID-99"),
    )

    calls = []

    def _fake_fetch(day, *, now=None, query_id_override=None, overwrite_only_if_changed=False):
        calls.append((day, query_id_override, overwrite_only_if_changed))
        return True

    monkeypatch.setattr(ib_ingest, "fetch_and_archive_day", _fake_fetch)

    sat_hkt = datetime(2026, 6, 6, 19, 30, tzinfo=_HKT)
    sat_utc = sat_hkt.astimezone(timezone.utc)
    sat_et = sat_hkt.astimezone(_ET)

    res1 = asyncio.run(sched._pull2_validate_latest(window, sat_utc, sat_et, now_mono=100.0))
    assert res1 == friday
    assert calls == [(friday, "VAL-QID-99", True)]

    # validated_at persisted in DB.
    db = db_session_factory()
    try:
        state = PostTradeAllocationRepository(db).get_sync_state(friday)
        assert state is not None
        assert state.validated_at == sat_utc.replace(tzinfo=None)
    finally:
        db.close()

    # Subsequent tick on Saturday or Sunday is skipped (even past backoff).
    res2 = asyncio.run(
        sched._pull2_validate_latest(window, sat_utc, sat_et, now_mono=5000.0)
    )
    assert res2 is None
    assert len(calls) == 1

    sun_hkt = datetime(2026, 6, 7, 12, 0, tzinfo=_HKT)
    res3 = asyncio.run(
        sched._pull2_validate_latest(
            window, sun_hkt.astimezone(timezone.utc), sun_hkt.astimezone(_ET), now_mono=9000.0
        )
    )
    assert res3 is None
    assert len(calls) == 1


def test_pull2_retries_after_backoff_without_stamping_on_failure(
    monkeypatch, db_session_factory
):
    monday = date(2026, 6, 8)
    window = [monday]

    monkeypatch.setattr(sched, "PTA_VALIDATION_TIME", "19:30")
    monkeypatch.setattr(sched, "PTA_VALIDATION_TZ", "Asia/Hong_Kong")
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: _fake_settings(ib_flex_retry_backoff_seconds=900),
    )

    calls = []
    should_fail = True

    def _fake_fetch(day, *, now=None, query_id_override=None, overwrite_only_if_changed=False):
        calls.append(day)
        if should_fail:
            raise FlexUnavailable("timeout")
        return False

    monkeypatch.setattr(ib_ingest, "fetch_and_archive_day", _fake_fetch)

    tue_hkt = datetime(2026, 6, 9, 19, 35, tzinfo=_HKT)
    tue_utc = tue_hkt.astimezone(timezone.utc)
    tue_et = tue_hkt.astimezone(_ET)

    # First attempt fails; validated_at remains unset.
    res1 = asyncio.run(sched._pull2_validate_latest(window, tue_utc, tue_et, now_mono=100.0))
    assert res1 is None
    assert calls == [monday]

    db = db_session_factory()
    try:
        assert PostTradeAllocationRepository(db).get_sync_state(monday) is None
    finally:
        db.close()

    # Inside backoff window: skipped.
    res2 = asyncio.run(sched._pull2_validate_latest(window, tue_utc, tue_et, now_mono=999.0))
    assert res2 is None
    assert calls == [monday]

    # After backoff elapses: succeeds even with changed=False and stamps validated_at.
    should_fail = False
    res3 = asyncio.run(sched._pull2_validate_latest(window, tue_utc, tue_et, now_mono=1000.0))
    assert res3 == monday
    assert calls == [monday, monday]

    db = db_session_factory()
    try:
        state = PostTradeAllocationRepository(db).get_sync_state(monday)
        assert state is not None
        assert state.validated_at == tue_utc.replace(tzinfo=None)
    finally:
        db.close()


# --- _run_scheduled ordering & resilience -------------------------------------


def test_run_scheduled_runs_pull1_then_pull2_then_archive_watcher(monkeypatch):
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", True)
    monkeypatch.setattr(sched, "PTA_VALIDATION_ENABLED", True)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr("app.core.config.get_settings", lambda: _fake_settings())

    calls: list[str] = []

    async def _fake_pull1(window, now_et):
        calls.append("pull1")
        return []

    async def _fake_pull2(window, now_utc, now_et):
        calls.append("pull2")
        return None

    async def _fake_docs(now_et):
        calls.append("docs")

    monkeypatch.setattr(sched, "_pull1_missing_xmls", _fake_pull1)
    monkeypatch.setattr(sched, "_pull2_validate_latest", _fake_pull2)
    monkeypatch.setattr(sched, "_run_documents", _fake_docs)

    asyncio.run(sched._run_scheduled(datetime(2026, 6, 9, 12, 0, tzinfo=timezone.utc)))
    assert calls == ["pull1", "pull2", "docs"]


def test_pull1_failure_does_not_block_archive_watcher(monkeypatch):
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", True)
    monkeypatch.setattr(sched, "PTA_VALIDATION_ENABLED", False)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr("app.core.config.get_settings", lambda: _fake_settings())
    monkeypatch.setattr(ib_ingest, "archived_days", lambda: [])

    def _boom_fetch(day, *, now=None, query_id_override=None, overwrite_only_if_changed=False):
        raise RuntimeError("IB exploded")

    monkeypatch.setattr(ib_ingest, "fetch_and_archive_day", _boom_fetch)

    doc_calls = []

    async def _fake_docs(now_et):
        doc_calls.append(now_et)

    monkeypatch.setattr(sched, "_run_documents", _fake_docs)

    asyncio.run(sched._run_scheduled(datetime(2026, 6, 3, 22, 30, tzinfo=timezone.utc)))
    assert len(doc_calls) == 1


def test_run_scheduled_skips_ingest_when_disabled(monkeypatch):
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    monkeypatch.setattr(sched, "PTA_VALIDATION_ENABLED", True)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr("app.core.config.get_settings", lambda: _fake_settings())

    calls: list[str] = []

    async def _fake_pull1(window, now_et):
        calls.append("pull1")
        return []

    async def _fake_pull2(window, now_utc, now_et):
        calls.append("pull2")
        return None

    async def _fake_docs(now_et):
        calls.append("docs")

    monkeypatch.setattr(sched, "_pull1_missing_xmls", _fake_pull1)
    monkeypatch.setattr(sched, "_pull2_validate_latest", _fake_pull2)
    monkeypatch.setattr(sched, "_run_documents", _fake_docs)

    asyncio.run(sched._run_scheduled(datetime(2026, 6, 9, 12, 0, tzinfo=timezone.utc)))
    assert calls == ["docs"]


def test_run_scheduled_skips_document_watcher_when_disabled(monkeypatch):
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", True)
    monkeypatch.setattr(sched, "PTA_VALIDATION_ENABLED", True)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", False)
    monkeypatch.setattr("app.core.config.get_settings", lambda: _fake_settings())

    calls: list[str] = []

    async def _fake_pull1(window, now_et):
        calls.append("pull1")
        return []

    async def _fake_pull2(window, now_utc, now_et):
        calls.append("pull2")
        return None

    def _boom_session_local():
        raise AssertionError("allocation DB session must not open when PTA_SCHEDULER_ENABLED is False")

    monkeypatch.setattr(sched, "_pull1_missing_xmls", _fake_pull1)
    monkeypatch.setattr(sched, "_pull2_validate_latest", _fake_pull2)
    monkeypatch.setattr("app.core.database.SessionLocal", _boom_session_local)

    asyncio.run(sched._run_scheduled(datetime(2026, 6, 9, 12, 0, tzinfo=timezone.utc)))
    assert calls == ["pull1", "pull2"]


def test_pull1_1018_rate_limit_halts_loop_and_resumes_after_10_minutes(monkeypatch):
    day1 = date(2026, 6, 1)
    day2 = date(2026, 6, 2)
    window = [day1, day2]
    now_et = datetime(2026, 6, 2, 19, 30, tzinfo=_ET)

    calls: list[date] = []
    rate_limit_once = [True]

    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: _fake_settings(ib_flex_retry_backoff_seconds=900),
    )
    monkeypatch.setattr(ib_ingest, "archived_days", lambda: [])

    def _fake_fetch(day, *, now=None, query_id_override=None, overwrite_only_if_changed=False):
        calls.append(day)
        if rate_limit_once[0]:
            rate_limit_once[0] = False
            flex_query._trigger_rate_limit_cooldown(cooldown_seconds=600, now_mono=1000.0)
            raise FlexRateLimited("1018: Too many requests", retry_after_seconds=600.0)
        return True

    monkeypatch.setattr(ib_ingest, "fetch_and_archive_day", _fake_fetch)

    # First tick hits 1018 on day1 -> stops before day2 and does NOT leave day1 in 15m backoff.
    res1 = asyncio.run(sched._pull1_missing_xmls(window, now_et, now_mono=1000.0))
    assert res1 == [day1]
    assert calls == [day1]
    assert day1 not in sched._last_pull1_attempt

    # During the 10-minute cooldown (t=1599): paused completely, zero calls.
    res2 = asyncio.run(sched._pull1_missing_xmls(window, now_et, now_mono=1599.0))
    assert res2 == []
    assert calls == [day1]

    # At t=1600 (exactly 10 minutes later): resumes immediately from day1 and completes both days.
    res3 = asyncio.run(sched._pull1_missing_xmls(window, now_et, now_mono=1600.0))
    assert res3 == [day1, day2]
    assert calls == [day1, day1, day2]


def test_pull2_1018_rate_limit_clears_backoff_and_skips_during_cooldown(
    monkeypatch, db_session_factory
):
    monday = date(2026, 6, 8)
    window = [monday]

    monkeypatch.setattr(sched, "PTA_VALIDATION_TIME", "19:30")
    monkeypatch.setattr(sched, "PTA_VALIDATION_TZ", "Asia/Hong_Kong")
    monkeypatch.setattr(
        "app.core.config.get_settings",
        lambda: _fake_settings(ib_flex_retry_backoff_seconds=900),
    )

    calls: list[date] = []
    rate_limit_once = [True]

    def _fake_fetch(day, *, now=None, query_id_override=None, overwrite_only_if_changed=False):
        calls.append(day)
        if rate_limit_once[0]:
            rate_limit_once[0] = False
            flex_query._trigger_rate_limit_cooldown(cooldown_seconds=600, now_mono=100.0)
            raise FlexRateLimited("1018: Too many requests", retry_after_seconds=600.0)
        return False

    monkeypatch.setattr(ib_ingest, "fetch_and_archive_day", _fake_fetch)

    tue_hkt = datetime(2026, 6, 9, 19, 35, tzinfo=_HKT)
    tue_utc = tue_hkt.astimezone(timezone.utc)
    tue_et = tue_hkt.astimezone(_ET)

    # First attempt hits 1018 -> cleared from _last_pull2_attempt, validated_at unset.
    assert asyncio.run(sched._pull2_validate_latest(window, tue_utc, tue_et, now_mono=100.0)) is None
    assert calls == [monday]
    assert monday not in sched._last_pull2_attempt

    # Inside 10-minute cooldown (t=699): skipped.
    assert asyncio.run(sched._pull2_validate_latest(window, tue_utc, tue_et, now_mono=699.0)) is None
    assert calls == [monday]

    # At t=700 (10 minutes later): resumes immediately (does not wait 15m) and succeeds.
    assert asyncio.run(sched._pull2_validate_latest(window, tue_utc, tue_et, now_mono=700.0)) == monday
    assert calls == [monday, monday]
