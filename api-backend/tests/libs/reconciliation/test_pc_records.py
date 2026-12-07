from datetime import date, datetime
from decimal import Decimal

from app.libs.reconciliation.pc_records import order_splits, parse_tag, pc_fills
from app.models.crm_records import PcOrderSplit
from app.models.pc_data import PcIbLink, PcTrade

DAY = date(2026, 6, 3)
STK_TAG = "{'IBExecID': ' 0000e1 ', 'IBTradeID': '77', 'IBConid': 756733}"


def _trade(sid, **kw):
    base = dict(
        source_event_id=sid, account_id="U1234567", trade_date_et=DAY, side="BUY",
        fill_quantity_abs=Decimal("10"), fill_quantity_signed=Decimal("10"),
        fill_price=Decimal("50.5"), fee_usd=Decimal("1.2"), symbol="SPY",
        security_type="equity", quote_currency="USD", contract_multiplier=Decimal("1"),
        strategy_tag=STK_TAG, ib_brokerage_ids="123",
    )
    base.update(kw)
    return PcTrade(**base)


NOW = datetime(2026, 12, 3, 12, 0, 0)


def _link(sid, link_class="pc", **kw):
    base = dict(
        link_id=sid.ljust(64, "0"), link_rule="pc-ib-v1", scope_key="s", trade_date_et=DAY,
        account_id="U1234567", link_class=link_class, source_event_id=sid, ib_trade_id="T9",
        ib_exec_id="EX9", ib_order_id="456", symbol="SPY", quantity_signed=Decimal("10"),
        price=Decimal("50.5"), load_batch_id="b" * 32, source_snapshot_utc=NOW, loaded_at_utc=NOW,
    )
    base.update(kw)
    return PcIbLink(**base)


def test_parse_tag():
    assert parse_tag("{'a': 1}") == {"a": 1}
    assert parse_tag("not a dict (") == {}
    assert parse_tag("[1, 2]") == {}
    assert parse_tag(None) == {}


def test_pc_fills_filters_and_maps_stk(session):
    session.add_all([
        _trade("a"),
        _link("a"),
        _trade("b", account_id="U9999999"),
        _trade("c", trade_date_et=date(2026, 6, 2)),
    ])
    session.flush()
    rows = pc_fills(session, DAY, {"U1234567"})
    assert [r["source_event_id"] for r in rows] == ["a"]
    r = rows[0]
    assert r["side"] == "BUY" and r["quantity"] == Decimal("10") and r["price"] == Decimal("50.5")
    assert (r["ib_exec_id"], r["ib_trade_id"], r["ib_order_id"]) == ("EX9", "T9", 456)
    assert r["link_class"] == "pc"
    assert r["instrument"] == {
        "ib_conid": 756733, "asset_category": "STK", "symbol": "SPY", "currency": "USD", "multiplier": 1,
    }


def test_opt_instrument(session):
    session.add(_trade(
        "o", security_type="equity_option", symbol="SPY 260619C00500000", underlying_symbol="SPY",
        option_expiry=date(2026, 6, 19), strike_price=Decimal("500"), option_right="C",
        contract_multiplier=Decimal("100"), side="SELL", fill_quantity_abs=Decimal("2"),
    ))
    session.flush()
    inst = pc_fills(session, DAY, {"U1234567"})[0]["instrument"]
    assert inst == {
        "ib_conid": 756733, "asset_category": "OPT", "symbol": "SPY", "currency": "USD",
        "multiplier": 100, "expiry": "2026-06-19", "strike": 500, "right": "C",
    }


def test_bad_tag_and_order_id(session):
    session.add_all([
        _trade("x", strategy_tag="garbage(", ib_brokerage_ids="12a"),
        _link("x", ib_order_id="12a"),
        _trade("y", strategy_tag=None, ib_brokerage_ids=None),
        _link("y", ib_order_id=None, ib_trade_id="T10"),
    ])
    session.flush()
    for r in pc_fills(session, DAY, {"U1234567"}):
        assert r["ib_order_id"] is None and r["instrument"] is None


def test_no_link_has_no_ids_even_if_tag_carries_them(session):
    session.add(_trade("n"))  # STK_TAG carries IBExecID/IBTradeID, brokerage ids "123"
    session.flush()
    (r,) = pc_fills(session, DAY, {"U1234567"})
    assert r["link_class"] is None
    assert (r["ib_exec_id"], r["ib_trade_id"], r["ib_order_id"]) == (None, None, None)
    assert r["instrument"]["ib_conid"] == 756733


def test_pc_only_link_class_is_reported(session):
    session.add_all([_trade("p"), _link("p", "pc_only", ib_exec_id=None, ib_trade_id="T8")])
    session.flush()
    assert pc_fills(session, DAY, {"U1234567"})[0]["link_class"] == "pc_only"


def test_order_splits_by_day(session):
    for ref, d in (("R1", DAY), ("R2", date(2026, 6, 2))):
        session.add(PcOrderSplit(
            order_ref=ref, ib_account="U1234567", trade_date=d, strategy_code="Z",
            quantity=5, plan_digest="d", recorded_at=datetime(2026, 6, 3),
        ))
    session.flush()
    assert order_splits(session, DAY) == [{"order_ref": "R1", "ib_account": "U1234567", "quantity": 5}]
