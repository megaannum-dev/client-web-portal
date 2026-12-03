"""generate_differences on sqlite: one signed row per booking version, re-checks send only what changed."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from app.core import signing
from app.core.config import get_settings
from app.core.crm_contract import US_HOLIDAYS
from app.libs.reconciliation import report
from app.models.crm_records import CrmIbDifference
from app.models.pc_data import PcIbLink, PcTrade
from app.models.post_trade_allocation import CrmPostTradeAllocation

FA, ACCT = "F9990000", "U9990001"


def _last_trading_day() -> date:
    day = datetime.now(ZoneInfo("America/New_York")).date() - timedelta(days=1)
    while day.weekday() >= 5 or day in US_HOLIDAYS:
        day -= timedelta(days=1)
    return day


DAY = _last_trading_day()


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


def _fill(exec_id="e1", qty=100):
    return {"line_type": "execution", "ib_trade_id": f"t-{exec_id}", "ib_exec_id": exec_id, "ib_order_id": 1,
            "order_ref": None, "ib_account": ACCT, "ib_trade_date": DAY.isoformat(),
            "executed_at": f"{DAY.isoformat()}T14:31:07+00:00", "side": "BUY", "quantity": qty, "price": 10.0,
            "ib_commission": -1.0, "ib_commission_currency": "USD",
            "instrument": {"ib_conid": 123456, "asset_category": "STK", "symbol": "XYZ", "currency": "USD",
                           "multiplier": 1}}


def _booking(session, version, *fills):
    doc = {"trade_date": DAY.isoformat(), "version": version, "fills": list(fills),
           "source": {"ib_report_kind": "flex_trade_confirmation", "ib_report_date": DAY.isoformat()}}
    session.add(CrmPostTradeAllocation(trade_date=DAY, version=version, document=json.dumps(doc)))
    session.commit()


def _pc(session, exec_id="e1", qty=100, event="ev1"):
    session.add(PcTrade(source_event_id=event, account_id=ACCT, trade_date_et=DAY, side="BUY",
                        fill_quantity_abs=Decimal(qty), fill_quantity_signed=Decimal(qty), fill_price=Decimal("10"),
                        fee_usd=Decimal("1")))
    now = datetime(2026, 12, 3)
    session.add(PcIbLink(link_id=event.ljust(64, "0"), link_rule="pc-ib-v1", scope_key="s", trade_date_et=DAY,
                         account_id=ACCT, link_class="pc", source_event_id=event, ib_trade_id=f"t-{exec_id}",
                         ib_exec_id=exec_id, symbol="XYZ", quantity_signed=Decimal(qty), price=Decimal("10"),
                         load_batch_id="b" * 32, source_snapshot_utc=now, loaded_at_utc=now))
    session.commit()


def _docs(session):
    return [json.loads(r.document) for r in session.query(CrmIbDifference).order_by(CrmIbDifference.id)]


def test_nothing_differs_still_writes_one_signed_empty_row(session):
    _booking(session, 1, _fill())
    _pc(session)
    assert len(report.generate_differences(session)) == 1
    [doc] = _docs(session)
    assert doc["difference_count"] == 0 and doc["post_trade_version"] == 1
    assert doc["integrity"]["key_id"] == "test-key" and doc["integrity"]["signature"]


def test_same_booking_version_is_checked_once(session):
    _booking(session, 1, _fill())
    report.generate_differences(session)
    assert report.generate_differences(session) == []
    assert len(_docs(session)) == 1


def test_new_version_resends_only_new_differences_and_keeps_ids(session):
    _booking(session, 1, _fill("e1"))                   # PC has nothing -> missing_in_pc e1
    report.generate_differences(session)
    _booking(session, 2, _fill("e1"), _fill("e2"))      # e2 is new
    report.generate_differences(session)
    first, second = _docs(session)
    assert [d["difference_id"] for d in first["differences"]] == [f"D-{DAY:%Y%m%d}-0001"]
    assert [(d["difference_id"], d["ib_exec_id"]) for d in second["differences"]] == [(f"D-{DAY:%Y%m%d}-0002", "e2")]


def test_no_signing_key_writes_nothing(session, monkeypatch):
    monkeypatch.setattr(report, "signing_available", lambda: False)
    _booking(session, 1, _fill())
    assert report.generate_differences(session) == []
    assert _docs(session) == []
