"""generate_differences on sqlite: one signed row per booking version, auto-resolution, repatch & lookback."""
from __future__ import annotations

import json
from datetime import date, datetime, time
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.core import signing
from app.core.config import get_settings
from app.libs.reconciliation import report
from app.models.crm_records import CrmIbDifference, PcRecordStatus
from app.models.pc_data import PcIbLink, PcTrade
from app.models.post_trade_allocation import CrmPostTradeAllocation

FA, ACCT = "F9990000", "U9990001"
_NY = ZoneInfo("America/New_York")
NOW_ET = datetime(2026, 11, 17, 10, 0, tzinfo=_NY)   # Tue; closed_through -> Mon 2026-11-16
DAY = date(2026, 11, 16)
PREV_DAY = date(2026, 11, 13)


def _reset() -> None:
    get_settings.cache_clear()
    signing._active_key.cache_clear()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("CRM_SIGNING_KEY_ID", "test-key")
    _reset()
    signing.ensure_key("test-key")
    monkeypatch.setattr(report, "get_settings", lambda: SimpleNamespace(ib_accounts={FA: [ACCT]}))
    yield
    _reset()


def _fill(exec_id="e1", qty=100, *, day: date = DAY):
    return {"line_type": "execution", "ib_trade_id": f"t-{exec_id}", "ib_exec_id": exec_id, "ib_order_id": 1,
            "order_ref": None, "ib_account": ACCT, "ib_trade_date": day.isoformat(),
            "executed_at": f"{day.isoformat()}T14:31:07+00:00", "side": "BUY", "quantity": qty, "price": 10.0,
            "ib_commission": -1.0, "ib_commission_currency": "USD",
            "instrument": {"ib_conid": 123456, "asset_category": "STK", "symbol": "XYZ", "currency": "USD",
                           "multiplier": 1}}


def _booking(session, version, *fills, day: date = DAY):
    doc = {"trade_date": day.isoformat(), "version": version, "fills": list(fills),
           "source": {"ib_report_kind": "flex_trade_confirmation", "ib_report_date": day.isoformat()}}
    session.add(CrmPostTradeAllocation(trade_date=day, version=version, document=json.dumps(doc)))
    session.commit()


def _pc(session, exec_id="e1", qty=100, event="ev1", *, day: date = DAY):
    session.add(PcTrade(source_event_id=event, account_id=ACCT, trade_date_et=day, side="BUY",
                        fill_quantity_abs=Decimal(qty), fill_quantity_signed=Decimal(qty), fill_price=Decimal("10"),
                        fee_usd=Decimal("1")))
    now = datetime(2026, 12, 3)
    session.add(PcIbLink(link_id=event.ljust(64, "0"), link_rule="pc-ib-v1", scope_key="s", trade_date_et=day,
                         account_id=ACCT, link_class="pc", source_event_id=event, ib_trade_id=f"t-{exec_id}",
                         ib_exec_id=exec_id, symbol="XYZ", quantity_signed=Decimal(qty), price=Decimal("10"),
                         load_batch_id="b" * 32, source_snapshot_utc=now, loaded_at_utc=now))
    session.commit()


def _docs(session, day: date | None = None):
    q = session.query(CrmIbDifference)
    if day is not None:
        q = q.filter(CrmIbDifference.trade_date == day)
    return [json.loads(r.document) for r in q.order_by(CrmIbDifference.id)]


def test_nothing_differs_still_writes_one_signed_empty_row(session):
    _booking(session, 1, _fill())
    _pc(session)
    assert len(report.generate_differences(session, now_et=NOW_ET)) == 1
    [doc] = _docs(session)
    assert doc["difference_count"] == 0 and doc["post_trade_version"] == 1
    assert doc["integrity"]["key_id"] == "test-key" and doc["integrity"]["signature"]


def test_same_booking_version_is_checked_once(session):
    _booking(session, 1, _fill())
    report.generate_differences(session, now_et=NOW_ET)
    assert report.generate_differences(session, now_et=NOW_ET) == []
    assert len(_docs(session)) == 1


def test_new_version_resends_only_new_differences_and_keeps_ids(session):
    _booking(session, 1, _fill("e1"))                   # PC has nothing -> missing_in_pc e1
    report.generate_differences(session, now_et=NOW_ET)
    _booking(session, 2, _fill("e1"), _fill("e2"))      # e2 is new
    report.generate_differences(session, now_et=NOW_ET)
    first, second = _docs(session)
    assert [d["difference_id"] for d in first["differences"]] == [f"D-{DAY:%Y%m%d}-0001"]
    assert [(d["difference_id"], d["ib_exec_id"]) for d in second["differences"]] == [(f"D-{DAY:%Y%m%d}-0002", "e2")]


def test_no_signing_key_writes_nothing(session, monkeypatch):
    monkeypatch.setattr(report, "signing_available", lambda: False)
    _booking(session, 1, _fill())
    assert report.generate_differences(session, now_et=NOW_ET) == []
    assert _docs(session) == []


def test_pta_v2_resolves_open_difference_with_crm_corrected(session):
    _booking(session, 1, _fill("e1"))
    assert len(report.generate_differences(session, now_et=NOW_ET)) == 1

    _booking(session, 2)  # revised PTA drops e1
    assert len(report.generate_differences(session, now_et=NOW_ET)) == 1

    first, second = _docs(session)
    assert first["differences"][0]["status"] == "open"
    assert second["post_trade_version"] == 2
    assert second["difference_count"] == 1
    closing = second["differences"][0]
    assert closing["difference_id"] == f"D-{DAY:%Y%m%d}-0001"
    assert closing["status"] == "resolved"
    assert closing["resolution"] == "crm_corrected"
    assert report.generate_differences(session, now_et=NOW_ET) == []


def test_late_pc_link_resolves_open_difference_with_raised_in_error(session):
    _booking(session, 1, _fill("e1"))
    assert len(report.generate_differences(session, now_et=NOW_ET)) == 1

    _pc(session, "e1")  # PC link arrives later at the same PTA v1
    assert len(report.generate_differences(session, now_et=NOW_ET)) == 1

    first, second = _docs(session)
    assert first["differences"][0]["status"] == "open"
    assert second["post_trade_version"] == 1
    closing = second["differences"][0]
    assert closing["difference_id"] == f"D-{DAY:%Y%m%d}-0001"
    assert closing["status"] == "resolved"
    assert closing["resolution"] == "raised_in_error"
    assert report.generate_differences(session, now_et=NOW_ET) == []


def test_repatch_only_skips_unreconciled_date_and_patches_reconciled_bump(session):
    _booking(session, 1, _fill("e1", day=DAY), day=DAY)
    assert len(report.generate_differences(session, now_et=NOW_ET)) == 1

    _booking(session, 1, _fill("e2", day=PREV_DAY), day=PREV_DAY)  # new unreconciled date
    assert report.generate_differences(session, now_et=NOW_ET, repatch_only=True) == []
    assert _docs(session, day=PREV_DAY) == []

    _booking(session, 2, day=DAY)  # bump already-reconciled DAY
    written = report.generate_differences(session, now_et=NOW_ET, repatch_only=True)
    assert [d for d, _ in written] == [DAY]
    assert _docs(session, day=PREV_DAY) == []
    assert _docs(session, day=DAY)[-1]["differences"][0]["status"] == "resolved"
    assert _docs(session, day=DAY)[-1]["differences"][0]["resolution"] == "crm_corrected"

    # Full run reconciles PREV_DAY.
    written_full = report.generate_differences(session, now_et=NOW_ET, repatch_only=False)
    assert [d for d, _ in written_full] == [PREV_DAY]


def test_rejected_status_forces_retry_at_same_version(session):
    _booking(session, 1, _fill("e1"))
    _pc(session, "e1")
    [(day, row1_id)] = report.generate_differences(session, now_et=NOW_ET)
    assert day == DAY

    session.add(PcRecordStatus(
        crm_table="crm_ib_differences",
        row_id=row1_id,
        checked_at=datetime(2026, 11, 17, 10, 5),
        status="rejected",
        errors='[{"code":"sig"}]',
        warnings="[]",
    ))
    session.commit()

    retried = report.generate_differences(session, now_et=NOW_ET, repatch_only=True)
    assert len(retried) == 1
    assert retried[0][0] == DAY and retried[0][1] != row1_id
    assert len(_docs(session)) == 2
    assert _docs(session)[-1]["post_trade_version"] == 1
    assert report.generate_differences(session, now_et=NOW_ET) == []


def test_active_window_supports_dates_older_than_30_days(session, monkeypatch):
    old_quarter_day = date(2026, 10, 5)   # 43 days before 2026-11-17
    old_year_day = date(2026, 2, 2)       # >9 months before 2026-11-17
    _booking(session, 1, _fill("e1", day=old_quarter_day), day=old_quarter_day)
    _pc(session, "e1", event="ev-q", day=old_quarter_day)
    _booking(session, 1, _fill("e2", day=old_year_day), day=old_year_day)
    _pc(session, "e2", event="ev-y", day=old_year_day)

    monkeypatch.setattr(report, "get_settings", lambda: SimpleNamespace(
        ib_accounts={FA: [ACCT]}, pta_lookback_period="month", ib_after_market=time(18, 0), pta_anchor_date=None,
    ))
    assert report.generate_differences(session, now_et=NOW_ET) == []

    monkeypatch.setattr(report, "get_settings", lambda: SimpleNamespace(
        ib_accounts={FA: [ACCT]}, pta_lookback_period="quarter", ib_after_market=time(18, 0), pta_anchor_date=None,
    ))
    assert [d for d, _ in report.generate_differences(session, now_et=NOW_ET)] == [old_quarter_day]

    monkeypatch.setattr(report, "get_settings", lambda: SimpleNamespace(
        ib_accounts={FA: [ACCT]}, pta_lookback_period="year", ib_after_market=time(18, 0), pta_anchor_date="20261116",
    ))
    assert [d for d, _ in report.generate_differences(session, now_et=NOW_ET)] == [old_year_day]
