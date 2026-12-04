"""The PTA scheduler runs the ib_difference check after the document run.

IB_DIFFERENCE_ENABLED defaults on. Turning it off skips the check. Turning the
document gate off does not.
"""
from __future__ import annotations

import asyncio

import pytest

from app.libs.post_trade_allocation import scheduler as sched
from app.libs.post_trade_allocation import service as pta_service
from app.libs.reconciliation import report


@pytest.fixture
def calls(monkeypatch):
    seen = []
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    monkeypatch.setattr(sched, "ALLOCATION_INGEST_ENABLED", False)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", True)
    monkeypatch.setattr(pta_service.PostTradeAllocationService, "run", lambda self: seen.append("pta") or [])
    monkeypatch.setattr(report, "generate_differences", lambda db: seen.append("diff") or [])
    return seen


def test_differences_run_after_the_document_run_by_default(calls):
    assert sched.IB_DIFFERENCE_ENABLED is True
    asyncio.run(sched._run_scheduled())
    assert calls == ["pta", "diff"]


def test_differences_skipped_when_disabled(monkeypatch, calls):
    monkeypatch.setattr(sched, "IB_DIFFERENCE_ENABLED", False)
    asyncio.run(sched._run_scheduled())
    assert calls == ["pta"]


def test_differences_still_run_when_the_document_gate_is_off(monkeypatch, calls):
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", False)
    asyncio.run(sched._run_scheduled())
    assert calls == ["diff"]
