"""Pure tests for app.libs.reconciliation.differences.diff (no DB)."""

import json
from decimal import Decimal as D

from app.libs.reconciliation.differences import diff

INST = {"ib_conid": 1, "asset_category": "STK", "symbol": "AAA", "currency": "USD", "multiplier": 1}


def fill(**kw):
    f = {
        "line_type": "execution", "ib_trade_id": "T1", "ib_exec_id": "E1", "ib_order_id": 7,
        "order_ref": "", "ib_account": "U1111111", "side": "BUY", "quantity": 10, "price": 5.5,
        "ib_commission": -1.0, "ib_commission_currency": "USD", "instrument": INST,
    }
    f.update(kw)
    return f


def pc(**kw):
    r = {
        "source_event_id": "s1", "ib_account": "U1111111", "side": "BUY", "quantity": D(10),
        "price": D("5.5"), "fee_usd": D("1.0"), "ib_exec_id": "E1", "ib_trade_id": "T1",
        "ib_order_id": 7, "instrument": INST, "link_class": "pc",
    }
    r.update(kw)
    return r


def run(fills, pcs, splits=(), alloc=()):
    out = diff({"trade_date": "2026-11-16", "fills": fills}, pcs, list(splits), list(alloc))
    json.dumps(out)
    return out


def kinds(out):
    return [d["kind"] for d in out]


def test_all_equal():
    assert run([fill()], [pc()]) == []


def test_missing_in_pc():
    (d,) = run([fill()], [])
    assert d["kind"] == "missing_in_pc" and d["pc_has"] is None and d["ib_has"] == {"quantity": 10}
    assert d["instrument"] == INST and d["status"] == "open" and d["trade_date"] == "2026-11-16"
    assert "difference_id" not in d


def test_missing_at_ib():
    (d,) = run([], [pc()])
    assert d["kind"] == "missing_at_ib" and d["ib_has"] is None and d["pc_has"] == {"quantity": 10}
    assert d["instrument"] == INST


def test_pc_only_link_is_missing_at_ib_not_paired():
    out = run([], [pc(link_class="pc_only", ib_exec_id=None, ib_trade_id=None)])
    assert kinds(out) == ["missing_at_ib"]


def test_no_link_never_pairs_even_with_matching_ib_ids():
    out = run([fill()], [pc(link_class=None)])
    assert sorted(kinds(out)) == ["missing_at_ib", "missing_in_pc"]


def test_missing_at_ib_without_instrument_is_other():
    (d,) = run([], [pc(instrument=None)])
    assert d["kind"] == "other" and "instrument" not in d


def test_side_or_quantity_is_other():
    (d,) = run([fill()], [pc(quantity=D(9))])
    assert d["kind"] == "other" and d["pc_has"] == {"quantity": 9} and d["ib_has"] == {"quantity": 10}
    (d,) = run([fill()], [pc(side="SELL")])
    assert d["kind"] == "other"


def test_price_differs_and_tolerance():
    (d,) = run([fill()], [pc(price=D("5.6"))])
    assert d["kind"] == "price_differs" and d["pc_has"] == {"price": 5.6} and d["ib_has"] == {"price": 5.5}
    assert d["instrument"] == INST
    assert run([fill()], [pc(price=D("5.5000005"))]) == []


def test_commission_differs():
    (d,) = run([fill()], [pc(fee_usd=D("1.5"))])
    assert d["kind"] == "commission_differs" and d["currency"] == "USD"
    assert d["pc_has"] == {"ib_commission": -1.5} and d["ib_has"] == {"ib_commission": -1}
    assert run([fill()], [pc(fee_usd=D("1.004"))]) == []


def test_commission_rebate_missed_by_abs_compare():
    # IB rebate +1.0 vs PC charge 1.0: abs() would call them equal; signed compare must not.
    (d,) = run([fill(ib_commission=1.0)], [pc(fee_usd=D("1.0"))])
    assert d["kind"] == "commission_differs"


def test_commission_non_usd_or_no_fee_skipped():
    assert run([fill(ib_commission_currency="EUR")], [pc(fee_usd=D("9"))]) == []
    assert run([fill()], [pc(fee_usd=None)]) == []


def test_split_differs_fair_share():
    fills = [
        fill(ib_exec_id="E1", ib_trade_id="T1", order_ref="O1", ib_account="U1111111", quantity=70),
        fill(ib_exec_id="E2", ib_trade_id="T2", order_ref="O1", ib_account="U2222222", quantity=30),
    ]
    pcs = [
        pc(ib_exec_id="E1", ib_trade_id="T1", quantity=D(70)),
        pc(ib_exec_id="E2", ib_trade_id="T2", ib_account="U2222222", quantity=D(30)),
    ]
    splits = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": 50},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 50},
    ]
    alloc = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": 70},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 30},
    ]
    out = run(fills, pcs, splits, alloc)
    assert kinds(out) == ["split_differs", "split_differs"]
    a = out[0]
    assert a["ib_account"] == "U1111111" and a["order_ref"] == "O1" and a["side"] == "BUY"
    assert a["pc_has"] == {"quantity": 50} and a["ib_has"] == {"quantity": 70}


def test_split_tolerance_under_one_unit():
    fills = [
        fill(ib_exec_id="E1", ib_trade_id="T1", order_ref="O1", quantity=10),
        fill(ib_exec_id="E2", ib_trade_id="T2", order_ref="O1", ib_account="U2222222", quantity=10),
    ]
    pcs = [
        pc(ib_exec_id="E1", ib_trade_id="T1", quantity=D(10)),
        pc(ib_exec_id="E2", ib_trade_id="T2", ib_account="U2222222", quantity=D(10)),
    ]
    # fair = 10.5 / 9.5, floored to 10 / 9. Booked 10 matches 10; 10 vs 9 is one share.
    splits = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": 21},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 19},
    ]
    alloc = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": 10},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 10},
    ]
    (d,) = run(fills, pcs, splits, alloc)
    assert d["kind"] == "split_differs" and d["ib_account"] == "U2222222"
    assert d["pc_has"] == {"quantity": 9} and d["ib_has"] == {"quantity": 10}


def test_buy_sell_fills_do_not_split_differ():
    fills = [
        fill(ib_exec_id="E1", ib_trade_id="T1", order_ref="O1", ib_account="U1111111", quantity=70),
        fill(ib_exec_id="E2", ib_trade_id="T2", order_ref="O1", ib_account="U2222222", quantity=30),
    ]
    pcs = [
        pc(ib_exec_id="E1", ib_trade_id="T1", quantity=D(70)),
        pc(ib_exec_id="E2", ib_trade_id="T2", ib_account="U2222222", quantity=D(30)),
    ]
    splits = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": 50},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 50},
    ]
    assert run(fills, pcs, splits) == []


def test_alloc_quantity_floors_toward_zero():
    # -10.9 books 10. Totals match, so this is the direct full-fill compare.
    alloc = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": D("-10.9")},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 40},
    ]
    splits = [
        {"order_ref": "O1", "ib_account": "U1111111", "quantity": 20},
        {"order_ref": "O1", "ib_account": "U2222222", "quantity": 30},
    ]
    out = run([], [], splits, alloc)
    assert [(d["ib_account"], d["pc_has"], d["ib_has"], d["side"]) for d in out] == [
        ("U1111111", {"quantity": 20}, {"quantity": 10}, "SELL"),
        ("U2222222", {"quantity": 30}, {"quantity": 40}, "BUY"),
    ]


def test_trade_id_fallback_pairing():
    assert run([fill()], [pc(ib_exec_id=None)]) == []


def test_same_exec_id_on_two_accounts_pairs_per_account():
    fills = [fill(ib_account="U1111111"), fill(ib_account="U2222222")]
    pcs = [pc(ib_account="U1111111"), pc(ib_account="U2222222")]
    assert run(fills, pcs) == []
    (d,) = run(fills, [pc(ib_account="U1111111")])
    assert d["kind"] == "missing_in_pc" and d["ib_account"] == "U2222222"


def test_non_execution_lines_ignored():
    assert run([fill(line_type="summary")], []) == []


def test_each_fill_pairs_once():
    out = run([fill()], [pc(), pc(source_event_id="s2")])
    assert kinds(out) == ["missing_at_ib"]
