"""PostTradeAllocationService.run(): daily `post_trade_allocation` document generation.

Run: .venv/Scripts/python.exe -m pytest -q tests/libs/post_trade_allocation/test_be3_service_run.py
"""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace

import pytest

from app.libs.post_trade_allocation import service as service_module
from app.libs.post_trade_allocation.contract import Issue
from app.libs.post_trade_allocation.service import PostTradeAllocationService
from app.models.post_trade_allocation import (
    CrmPostTradeAllocation,
    CrmPostTradeAllocationCheck,
)
from tests.libs.post_trade_allocation.conftest import make_fill, use_archive

WED = date(2026, 6, 3)


@pytest.fixture
def service(session):
    return PostTradeAllocationService(session)


def _docs(session, day=None):
    q = session.query(CrmPostTradeAllocation).order_by(
        CrmPostTradeAllocation.trade_date, CrmPostTradeAllocation.version
    )
    if day:
        q = q.filter_by(trade_date=day)
    return q.all()


def test_no_archive_at_all_writes_nothing(session, service):
    use_archive(records={})

    assert service.run() == []
    assert _docs(session) == []


def test_first_run_writes_v1_and_a_check_row(session, service):
    use_archive(records={"20260603": [make_fill()]})

    assert service.run() == [(WED, 1)]

    [row] = _docs(session)
    doc = json.loads(row.document)
    assert (row.trade_date, row.version) == (WED, 1)
    assert doc["version"] == 1
    assert doc["supersedes"] is None
    assert doc["fill_count"] == 1
    check = session.get(CrmPostTradeAllocationCheck, row.id)
    assert check is not None
    assert check.status in ("accepted", "accepted_with_warnings", "rejected")


def test_rerun_on_the_same_statement_writes_nothing_new(session, service):
    use_archive(records={"20260603": [make_fill()]})
    service.run()

    assert service.run() == []
    assert len(_docs(session)) == 1


def test_changed_statement_for_a_known_day_is_not_regenerated_by_run(session, service):
    """A day with a document is never pending, so run() leaves it alone even
    if the archived statement later changes."""
    use_archive(records={"20260603": [make_fill()]})
    service.run()
    use_archive(records={"20260603": [make_fill(), make_fill(trade_id="T2")]})

    assert service.run() == []
    assert len(_docs(session)) == 1


def test_weekday_with_no_fills_still_gets_a_document(session, service):
    use_archive(empty=("20260603",))

    assert service.run() == [(WED, 1)]

    doc = json.loads(_docs(session)[0].document)
    assert doc["fill_count"] == 0
    assert doc["fills"] == []


def test_weekends_and_holidays_are_skipped_but_trading_days_between_are_filled(session, service):
    # Floor = Thu 2026-07-02 (seeded). Fri 07-03 is the observed Independence Day
    # holiday, 07-04/05 a weekend, so Mon 07-06 is the next trading day.
    service.repo.insert_document(date(2026, 7, 2), 1, "{}")
    use_archive(empty=("20260702", "20260703", "20260706"))

    written = service.run()

    assert written == [(date(2026, 7, 6), 1)]


def test_missing_statement_is_skipped_and_retried_next_run(session, service, monkeypatch):
    service.repo.insert_document(date(2026, 6, 2), 1, "{}")
    # Anchor pinned to Wed 06-03, whose statement was never delivered.
    monkeypatch.setattr(
        service_module,
        "get_settings",
        lambda: SimpleNamespace(ib_accounts={"F1": ["U1"]}, pta_anchor_date="20260603"),
    )
    use_archive()

    assert service.run() == []
    assert _docs(session, WED) == []

    use_archive(empty=("20260603",))
    assert service.run() == [(WED, 1)]


def test_checker_exception_keeps_the_document_and_writes_no_check_row(session, service, monkeypatch):
    use_archive(records={"20260603": [make_fill()]})

    def boom(*a, **k):
        raise RuntimeError("checker down")

    monkeypatch.setattr(service_module, "check_issues", boom)

    assert service.run() == [(WED, 1)]
    assert len(_docs(session)) == 1
    assert session.query(CrmPostTradeAllocationCheck).count() == 0


def test_rejected_document_is_still_inserted_with_status_rejected(session, service, monkeypatch):
    use_archive(records={"20260603": [make_fill()]})
    monkeypatch.setattr(
        service_module, "check_issues", lambda *a, **k: ([Issue("x.bad", "document", "bad")], [])
    )

    assert service.run() == [(WED, 1)]

    [row] = _docs(session)
    check = session.get(CrmPostTradeAllocationCheck, row.id)
    assert check.status == "rejected"
    assert json.loads(check.errors)[0]["code"] == "x.bad"


def test_more_than_one_fa_master_is_a_runtime_error(session, service, monkeypatch):
    monkeypatch.setattr(
        service_module,
        "get_settings",
        lambda: SimpleNamespace(ib_accounts={"F1": ["U1"], "F2": ["U2"]}, pta_anchor_date=None),
    )

    with pytest.raises(RuntimeError):
        service.run()
