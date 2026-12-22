"""PostTradeAllocationService.run(): daily `post_trade_allocation` document generation.

Run: .venv/Scripts/python.exe -m pytest -q tests/libs/post_trade_allocation/test_be3_service_run.py
"""

from __future__ import annotations

import json
import logging
from datetime import date
from types import SimpleNamespace

import pytest

from app.core import signing
from app.core.config import get_settings
from app.libs.post_trade_allocation import service as service_module
from app.libs.post_trade_allocation.contract import Issue
from app.libs.post_trade_allocation.service import PostTradeAllocationService
from app.models.post_trade_allocation import CrmPostTradeAllocation
from tests.libs.post_trade_allocation.conftest import make_fill, use_archive

WED = date(2026, 6, 3)


def _reset() -> None:
    get_settings.cache_clear()
    signing._active_key.cache_clear()


@pytest.fixture(autouse=True)
def signing_key(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("CRM_SIGNING_KEY_ID", "test-key")
    monkeypatch.setenv("PTA_ANCHOR_DATE", "20260603")
    _reset()
    signing.ensure_key("test-key")
    yield
    _reset()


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


def test_first_run_writes_v1_and_logs_the_check(session, service, caplog):
    use_archive(records={"20260603": [make_fill()]})

    with caplog.at_level(logging.INFO, logger=service_module.logger.name):
        assert service.run() == [(WED, 1)]

    [row] = _docs(session)
    doc = json.loads(row.document)
    assert (row.trade_date, row.version) == (WED, 1)
    assert doc["version"] == 1
    assert doc["supersedes"] is None
    assert doc["fill_count"] == 1
    assert any("check=" in r.getMessage() for r in caplog.records)


def test_first_run_document_is_signed_and_complete(session, service):
    use_archive(records={"20260603": [make_fill()]})
    service.run()

    doc = json.loads(_docs(session)[0].document)
    assert doc["complete"] is True
    assert doc["integrity"]["key_id"] == "test-key" and doc["integrity"]["signature"]


def test_no_signing_key_writes_nothing(session, service, monkeypatch):
    use_archive(records={"20260603": [make_fill()]})
    monkeypatch.setattr(service_module, "signing_available", lambda: False)

    assert service.run() == []
    assert _docs(session) == []


def test_rerun_on_the_same_statement_writes_nothing_new(session, service):
    use_archive(records={"20260603": [make_fill()]})
    service.run()

    assert service.run() == []
    assert len(_docs(session)) == 1


def test_changed_statement_for_a_known_day_generates_v2_superseding_v1(session, service):
    """When an archived statement changes within the active window, run()
    repatches DB rows and emits v2 superseding v1."""
    use_archive(records={"20260603": [make_fill()]})
    assert service.run() == [(WED, 1)]
    use_archive(records={"20260603": [make_fill(), make_fill(trade_id="T2")]})

    assert service.run() == [(WED, 2)]
    v1_row, v2_row = _docs(session)
    v1, v2 = json.loads(v1_row.document), json.loads(v2_row.document)
    assert v2["version"] == 2
    assert v2["supersedes"] == v1["report_id"]
    assert v2["report_id"] != v1["report_id"]
    assert v2["fill_count"] == 2


def test_weekday_with_no_fills_still_gets_a_document(session, service):
    use_archive(empty=("20260603",))

    assert service.run() == [(WED, 1)]

    doc = json.loads(_docs(session)[0].document)
    assert doc["fill_count"] == 0
    assert doc["fills"] == []


def test_weekends_and_holidays_are_skipped_but_trading_days_between_are_filled(
    session, service, monkeypatch
):
    # Anchor = Mon 2026-07-06. Fri 07-03 is the observed Independence Day
    # holiday, 07-04/05 a weekend, so only Mon 07-06 is generated from the
    # delivered archive files (07-02 already seeded with a document and absent
    # from the archive).
    monkeypatch.setenv("PTA_ANCHOR_DATE", "20260706")
    get_settings.cache_clear()
    service.repo.insert_document(date(2026, 7, 2), 1, "{}")
    use_archive(empty=("20260703", "20260706"))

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


def test_checker_exception_keeps_the_document(session, service, monkeypatch):
    use_archive(records={"20260603": [make_fill()]})

    def boom(*a, **k):
        raise RuntimeError("checker down")

    monkeypatch.setattr(service_module, "check_issues", boom)

    assert service.run() == [(WED, 1)]
    assert len(_docs(session)) == 1


def test_rejected_document_is_still_inserted_and_logged_as_error(session, service, monkeypatch, caplog):
    use_archive(records={"20260603": [make_fill()]})
    monkeypatch.setattr(
        service_module, "check_issues", lambda *a, **k: ([Issue("x.bad", "document", "bad")], [])
    )

    with caplog.at_level(logging.INFO, logger=service_module.logger.name):
        assert service.run() == [(WED, 1)]

    assert len(_docs(session)) == 1
    [rec] = [r for r in caplog.records if "check=" in r.getMessage()]
    assert rec.levelno == logging.ERROR
    assert "check=rejected" in rec.getMessage() and "x.bad" in rec.getMessage()


def test_more_than_one_fa_master_is_a_runtime_error(session, service, monkeypatch):
    monkeypatch.setattr(
        service_module,
        "get_settings",
        lambda: SimpleNamespace(ib_accounts={"F1": ["U1"], "F2": ["U2"]}, pta_anchor_date=None),
    )

    with pytest.raises(RuntimeError):
        service.run()
