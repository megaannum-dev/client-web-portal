"""Tests for the PTA 60s scheduler (gating, tick loop, and clean no-op runs).

Run: .venv/Scripts/python.exe -m pytest -q tests/libs/post_trade_allocation/test_be8_scheduler.py
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base
from app.libs.post_trade_allocation import scheduler as sched


class _FakeAsyncioNamespace:
    """Stands in for the `asyncio` name inside scheduler modules only."""

    CancelledError = asyncio.CancelledError

    @staticmethod
    def create_task(coro, name=None):
        return asyncio.create_task(coro)

    @staticmethod
    async def sleep(_seconds):
        return None

    @staticmethod
    async def to_thread(fn, *args, **kwargs):
        return fn(*args, **kwargs)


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


# --- Removed legacy state / reconciliation coupling ---------------------------


def test_pta_scheduler_has_no_fired_today_or_reconciliation_surface():
    assert not hasattr(sched, "_fired_today")
    assert not hasattr(sched, "_armed_day")
    assert not hasattr(sched, "_should_fire")
    assert not hasattr(sched, "_due")
    assert not hasattr(sched, "_missing_document_days")
    assert not hasattr(sched, "_run_differences")
    assert not hasattr(sched, "IB_DIFFERENCE_ENABLED")


# --- start_scheduler() / _gates_open() gating ---------------------------------


def test_start_scheduler_returns_none_only_when_both_gates_disabled(monkeypatch):
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", False)
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    assert sched._gates_open() is False
    assert sched.start_scheduler() is None


def test_gates_open_when_only_ingest_enabled(monkeypatch):
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", False)
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", True)
    assert sched._gates_open() is True


def test_gates_open_when_only_document_watcher_enabled(monkeypatch):
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    assert sched._gates_open() is True


def test_start_scheduler_returns_task_when_enabled(monkeypatch):
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    monkeypatch.setattr(sched, "asyncio", _FakeAsyncioNamespace())

    async def _run():
        task = sched.start_scheduler()
        assert isinstance(task, asyncio.Task)
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass

    asyncio.run(_run())


def test_scheduler_defaults_are_enabled_without_env_override():
    from datetime import time as dt_time
    from app.core.config import Settings

    assert sched.PTA_SCHEDULER_ENABLED is True
    assert sched.IB_INGEST_ENABLED is True
    assert sched.PTA_VALIDATION_ENABLED is True
    assert Settings(_env_file=None).pta_validation_time == dt_time(7, 0)
    assert sched.PTA_VALIDATION_TZ == "Asia/Hong_Kong"
    assert sched.PTA_SCHEDULER_TZ == "America/New_York"


# --- make_task(): runs every 60s tick without run_condition -------------------


def test_make_task_has_no_run_condition_and_runs_every_tick(monkeypatch):
    import app.core.scheduler as interval_scheduler

    task = sched.make_task()
    assert task.task_name == "pta_scheduler"
    assert task.tick == 60
    assert task.run_condition is None
    assert task.work == [sched._run_scheduled]

    calls = []

    async def _fake_run_scheduled():
        calls.append(1)
        if len(calls) >= 2:
            raise asyncio.CancelledError("stop after two ticks")

    monkeypatch.setattr(interval_scheduler, "asyncio", _FakeAsyncioNamespace())
    monkeypatch.setattr(sched, "_run_scheduled", _fake_run_scheduled)

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(sched.make_task()._run())

    assert calls == [1, 1]


def test_tick_exception_is_logged_not_raised(monkeypatch, caplog):
    import app.core.scheduler as interval_scheduler

    attempts = []

    async def _boom():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("boom")
        raise asyncio.CancelledError("end loop")

    monkeypatch.setattr(interval_scheduler, "asyncio", _FakeAsyncioNamespace())
    monkeypatch.setattr(sched, "_run_scheduled", _boom)

    with caplog.at_level(logging.ERROR):
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(sched.make_task()._run())

    assert attempts == [1, 1]
    assert "unexpected error in tick" in caplog.text


# --- _run_scheduled(): clean no-op when archive is empty ----------------------


def test_run_scheduled_with_nothing_to_allocate_completes_cleanly(
    monkeypatch, db_session_factory, caplog
):
    from app.models.post_trade_allocation import CrmPostTradeAllocation

    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)

    with caplog.at_level(logging.INFO):
        asyncio.run(sched._run_scheduled(datetime(2026, 6, 3, 22, 30, tzinfo=timezone.utc)))

    Session = db_session_factory
    db = Session()
    try:
        assert db.query(CrmPostTradeAllocation).count() == 0
    finally:
        db.close()

    assert "PTA scheduler: nothing to generate" in caplog.text
    assert "run completed" not in caplog.text
    assert "run failed" not in caplog.text


# --- Manual route independence ------------------------------------------------


def test_manual_route_availability_is_independent_of_scheduler_flag():
    from app.libs.post_trade_allocation import router as pta_router

    assert not hasattr(pta_router, "PTA_SCHEDULER_ENABLED")
    assert not hasattr(pta_router, "start_scheduler")
