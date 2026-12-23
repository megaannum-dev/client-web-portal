"""Tests for the dedicated HKT reconciliation scheduler."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from app.core import database
from app.libs.reconciliation import report
from app.libs.reconciliation import scheduler as sched

_HKT = ZoneInfo("Asia/Hong_Kong")
_ET = ZoneInfo("America/New_York")


class _FakeSession:
    def __init__(self) -> None:
        self.rolled_back = False
        self.closed = False

    def rollback(self) -> None:
        self.rolled_back = True

    def close(self) -> None:
        self.closed = True


def _utc(year: int, month: int, day: int, hour: int, minute: int) -> datetime:
    """Build a UTC datetime corresponding to the given Asia/Hong_Kong wall time."""
    return datetime(year, month, day, hour, minute, tzinfo=_HKT).astimezone(timezone.utc)


@pytest.fixture(autouse=True)
def reset_scheduler_state(monkeypatch):
    sched._fired_slots.clear()
    monkeypatch.setattr(sched, "RECONCILE_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(sched, "RECONCILE_SCHEDULER_TZ", "Asia/Hong_Kong")
    monkeypatch.setattr(sched, "RECONCILE_SCHEDULER_TIMES", "20:15")
    yield
    sched._fired_slots.clear()


@pytest.fixture
def fake_db(monkeypatch):
    sessions: list[_FakeSession] = []

    def _make_session() -> _FakeSession:
        db = _FakeSession()
        sessions.append(db)
        return db

    monkeypatch.setattr(database, "SessionLocal", _make_session)
    return sessions


def test_start_scheduler_disabled_returns_none(monkeypatch):
    monkeypatch.setattr(sched, "RECONCILE_SCHEDULER_ENABLED", False)
    assert sched.start_scheduler() is None


def test_start_scheduler_enabled_returns_task():
    async def _run():
        task = sched.start_scheduler()
        assert isinstance(task, asyncio.Task)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_run())


def test_parse_times():
    assert sched.parse_times("20:15") == [(20, 15)]
    assert sched.parse_times("06:30, 20:15") == [(6, 30), (20, 15)]
    assert sched.parse_times(" 20:15 , 06:30 , , 20:15 , ") == [(6, 30), (20, 15)]


@pytest.mark.parametrize("bad", ["24:00", "12:60", "12:00:00", "not-a-time"])
def test_parse_times_rejects_invalid(bad):
    with pytest.raises(ValueError):
        sched.parse_times(bad)


def test_before_scheduled_time_runs_repatch_only(monkeypatch, fake_db):
    calls: list[dict] = []

    def _gen(db, *, now_et, repatch_only):
        calls.append({"db": db, "now_et": now_et, "repatch_only": repatch_only})
        return []

    monkeypatch.setattr(report, "generate_differences", _gen)

    ts = _utc(2026, 6, 3, 20, 14)
    asyncio.run(sched._run_tick(now_utc=ts))

    assert len(calls) == 1
    assert calls[0]["repatch_only"] is True
    assert calls[0]["now_et"] == ts.astimezone(_ET)
    assert sched._fired_slots == set()
    assert fake_db[-1].closed is True
    assert fake_db[-1].rolled_back is False


def test_at_scheduled_time_fires_full_once_then_repatch_only(monkeypatch, fake_db):
    calls: list[bool] = []

    def _gen(db, *, now_et, repatch_only):
        calls.append(repatch_only)
        return []

    monkeypatch.setattr(report, "generate_differences", _gen)

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 15)))
    assert calls == [False]
    assert sched._fired_slots == {("2026-06-03", (20, 15))}

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 16)))
    assert calls == [False, True]
    assert sched._fired_slots == {("2026-06-03", (20, 15))}


def test_multi_slot_schedule(monkeypatch, fake_db):
    monkeypatch.setattr(sched, "RECONCILE_SCHEDULER_TIMES", "06:30,20:15")
    calls: list[bool] = []

    def _gen(db, *, now_et, repatch_only):
        calls.append(repatch_only)
        return []

    monkeypatch.setattr(report, "generate_differences", _gen)

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 6, 30)))
    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 12, 0)))
    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 15)))
    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 16)))

    assert calls == [False, True, False, True]
    assert sched._fired_slots == {("2026-06-03", (6, 30)), ("2026-06-03", (20, 15))}


def test_failed_scheduled_tick_does_not_mark_slot_fired(monkeypatch, fake_db):
    attempts: list[bool] = []

    def _gen(db, *, now_et, repatch_only):
        attempts.append(repatch_only)
        if len(attempts) == 1:
            raise RuntimeError("boom")
        return []

    monkeypatch.setattr(report, "generate_differences", _gen)

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 15)))
    assert attempts == [False]
    assert sched._fired_slots == set()
    assert fake_db[0].rolled_back is True
    assert fake_db[0].closed is True

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 16)))
    assert attempts == [False, False]
    assert sched._fired_slots == {("2026-06-03", (20, 15))}
    assert fake_db[1].rolled_back is False
    assert fake_db[1].closed is True


def test_prunes_previous_day_slots(monkeypatch, fake_db):
    calls: list[bool] = []

    def _gen(db, *, now_et, repatch_only):
        calls.append(repatch_only)
        return []

    monkeypatch.setattr(report, "generate_differences", _gen)

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 3, 20, 15)))
    assert sched._fired_slots == {("2026-06-03", (20, 15))}

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 4, 0, 1)))
    assert sched._fired_slots == set()

    asyncio.run(sched._run_tick(now_utc=_utc(2026, 6, 4, 20, 15)))
    assert sched._fired_slots == {("2026-06-04", (20, 15))}
    assert calls == [False, True, False]
