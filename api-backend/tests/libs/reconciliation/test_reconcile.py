"""Tests for the fill-level break engine (app/libs/reconciliation/_reconcile.py).

Pure and DB-free: rows are built by hand, anchored with `pair_fills`, folded with
`build_trades` and reconciled -- no source mapper, no session.

Rule under test: fills pair by id (`fill_key`); orders and trades only roll up.
"""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from zoneinfo import ZoneInfo

from app.libs.reconciliation._reconcile import pair_fills, reconcile
from app.libs.reconciliation._tree import build_trades, order_ref, trade_ref
from app.schemas.unified_execution import ReconSummary, TradeNode, UnifiedExecutionRow, _Node

ALL = {"CRM", "IB", "PC"}
_UTC = ZoneInfo("UTC")
KEY = "U17935787|T1"


def _row(system: str, **overrides: object) -> UnifiedExecutionRow:
    """One reconcilable row. Defaults match across systems, so any break in a test
    comes from that test's overrides and nothing else."""
    fields: dict[str, object] = dict(
        system=system,
        account="U17935787",
        txn_type="order",
        symbol="SPY260828C00774000",
        descrpt="SPY 28AUG26 774 C",
        # PC has no venue column at all -- structural null, not a data gap.
        exchange=None if system == "PC" else "CBOE",
        currency="USD",
        asset_cat="OPT",
        sub_cat="CALL",
        trade_date=date(2026, 8, 11),
        direction="BUY",
        price=Decimal("1.50"),
        qty=Decimal("1"),
        trade_amt=Decimal("150.00"),
        fee=Decimal("1.05"),
        settlement_amt=Decimal("148.95"),
        status="Filled",
        txn_time_utc=datetime(2026, 8, 11, 13, 30, tzinfo=_UTC),
        group_ref="g1",
        fill_key=None,
        fee_currency="USD",
        link=None,
        anchor=None,
    )
    fields.update(overrides)
    return UnifiedExecutionRow(**fields)


def _fill(system: str, key: str | None = KEY, **overrides: object) -> UnifiedExecutionRow:
    """An execution row. PC fills default to a linked ('pc') fill."""
    if system == "PC":
        overrides.setdefault("link", "pc")
    return _row(system, txn_type="execution", fill_key=key, **overrides)


def _trio() -> list[UnifiedExecutionRow]:
    """One order + one fill per system, all agreeing."""
    return [r for s in ("CRM", "IB", "PC") for r in (_row(s), _fill(s))]


def _recon(
    rows: list[UnifiedExecutionRow], live: set[str] = ALL
) -> tuple[list[TradeNode], ReconSummary]:
    pair_fills(rows)
    trades = build_trades(rows)
    return trades, reconcile(trades, live)


def _nodes(trades: list[TradeNode]) -> list[_Node]:
    """Every real (non-placeholder) node in the tree."""
    return [n for t in trades for o in t.orders for n in (o, *o.executions) if not n.missing]


def _fills(trades: list[TradeNode]) -> list[_Node]:
    return [n for n in _nodes(trades) if n.txn_type == "execution"]


def _placeholders(trades: list[TradeNode]) -> list[_Node]:
    return [n for t in trades for o in t.orders for n in (o, *o.executions) if n.missing]


def _order(trade: TradeNode, system: str):
    return next(o for o in trade.orders if o.system == system and not o.missing)


# --- the happy path -----------------------------------------------------------


def test_clean_three_way_match_reports_nothing() -> None:
    trades, summary = _recon(_trio())

    assert all(not n.breaks and not n.missing_from for n in _nodes(trades))
    assert summary.broken_rows == []
    assert summary.missing_rows == []
    assert summary.by_field == {}
    assert summary.unlinked_pc_rows == []
    assert summary.missing_by_system == {"CRM": 0, "IB": 0, "PC": 0}
    assert len(trades) == 1 and not trades[0].breaks and not trades[0].missing_from


def test_pc_null_exchange_is_not_an_exchange_break() -> None:
    trades, _ = _recon(_trio())

    assert all("exchange" not in n.breaks for n in _nodes(trades))


# --- pairing is by id, not by time --------------------------------------------


def test_crm_and_ib_with_the_same_trade_id_pair_even_hours_apart() -> None:
    rows = [
        _row("CRM"),
        _fill("CRM", txn_time_utc=datetime(2026, 8, 11, 13, 30, tzinfo=_UTC)),
        _row("IB"),
        _fill("IB", txn_time_utc=datetime(2026, 8, 11, 20, 20, tzinfo=_UTC)),
    ]

    trades, summary = _recon(rows, {"CRM", "IB"})

    assert _placeholders(trades) == []
    assert all(not n.breaks and not n.missing_from for n in _nodes(trades))
    assert summary.missing_by_system == {"CRM": 0, "IB": 0}


def test_different_trade_ids_never_pair_even_at_the_same_instant() -> None:
    rows = [
        _row("CRM"),
        _fill("CRM", key="U17935787|T1"),
        _row("IB"),
        _fill("IB", key="U17935787|T2"),
    ]

    trades, summary = _recon(rows, {"CRM", "IB"})

    by_key = {f.fill_key: f.missing_from for f in _fills(trades)}
    assert by_key == {"U17935787|T1": ["IB"], "U17935787|T2": ["CRM"]}
    assert summary.missing_by_system == {"CRM": 1, "IB": 1}
    assert summary.by_field == {}  # missing, not a field disagreement


# --- field breaks roll up ------------------------------------------------------


def test_exchange_disagreement_between_crm_and_ib_breaks_the_fills() -> None:
    rows = _trio()
    ib = next(r for r in rows if r.system == "IB" and r.txn_type == "execution")
    ib.exchange = "AMEX"

    trades, summary = _recon(rows)

    assert all(f.breaks == ["exchange"] for f in _fills(trades))
    assert summary.by_field == {"exchange": 1}
    # ...and the break rolls up to every order and to the trade
    assert all(o.breaks == ["exchange"] for o in trades[0].orders)
    assert trades[0].breaks == ["exchange"]


def test_a_qty_difference_breaks_the_fill_its_orders_and_the_trade() -> None:
    rows = [r for r in _trio() if not (r.system == "PC" and r.txn_type == "execution")]
    rows.append(_fill("PC", qty=Decimal("2")))

    trades, summary = _recon(rows)

    assert all(f.breaks == ["qty"] for f in _fills(trades))
    assert all("qty" in o.breaks for o in trades[0].orders)
    assert trades[0].breaks == ["qty"]
    assert summary.by_field == {"qty": 1}
    assert len(summary.broken_rows) == 6  # 3 fills + 3 orders


def test_order_level_qty_alone_is_never_a_break() -> None:
    """Orders are grouping only: only fills reconcile."""
    rows = [_row("CRM"), _row("IB", qty=Decimal("9")), _fill("CRM"), _fill("IB")]

    trades, summary = _recon(rows, {"CRM", "IB"})

    assert summary.by_field == {}
    assert trades[0].breaks == []


def test_price_is_compared_with_tolerance() -> None:
    within = [_fill("CRM"), _fill("IB", price=Decimal("1.5000005"))]
    beyond = [_fill("CRM"), _fill("IB", price=Decimal("1.51"))]

    _, ok = _recon(within, {"CRM", "IB"})
    trades, bad = _recon(beyond, {"CRM", "IB"})

    assert ok.by_field == {}
    assert bad.by_field == {"price": 1}
    assert all(f.breaks == ["price"] for f in _fills(trades))


def test_a_fee_difference_above_tolerance_in_one_currency_is_a_fee_break() -> None:
    trades, summary = _recon([_fill("IB"), _fill("PC", fee=Decimal("1.06"))], {"IB", "PC"})

    assert summary.by_field == {"fee": 1}
    assert all(f.breaks == ["fee"] for f in _fills(trades))
    assert trades[0].breaks == ["fee"]


def test_a_fee_difference_within_tolerance_is_not_a_break() -> None:
    _, summary = _recon([_fill("IB"), _fill("PC", fee=Decimal("1.054"))], {"IB", "PC"})

    assert summary.by_field == {}


def test_fee_is_not_compared_when_ib_commission_is_not_usd() -> None:
    rows = [_fill("IB", fee_currency="CAD", fee=Decimal("1.40")), _fill("PC", fee=Decimal("1.05"))]

    _, summary = _recon(rows, {"IB", "PC"})

    assert summary.by_field == {}


def test_currency_and_sub_cat_are_compared() -> None:
    rows = [
        _fill("CRM"),
        _fill("IB", currency="CAD", sub_cat="PUT"),
        _fill("PC"),
    ]
    _, summary = _recon(rows)

    assert summary.by_field == {"currency": 1, "sub_cat": 1}


def test_a_linked_pc_fill_with_a_different_symbol_is_filed_under_the_ib_trade() -> None:
    """The symbol/date used to be the trade key, so this read as 'missing on both
    sides'. Now it is one trade with a field break on the linked fills."""
    rows = [
        _row("IB"),
        _fill("IB"),
        _row("PC", symbol="QQQ260828C00719000", trade_date=date(2026, 8, 12)),
        _fill("PC", symbol="QQQ260828C00719000", trade_date=date(2026, 8, 12)),
    ]

    trades, summary = _recon(rows, {"IB", "PC"})

    assert len(trades) == 1
    assert {o.system for o in trades[0].orders} == {"IB", "PC"}
    assert summary.by_field == {"symbol": 1, "trade_date": 1}
    assert all(f.breaks == ["symbol", "trade_date"] for f in _fills(trades))
    assert summary.missing_rows == []


# --- missing fills -------------------------------------------------------------


def test_a_missing_fill_gets_a_placeholder_and_breaks_its_order_and_trade() -> None:
    rows = [_row("CRM"), _fill("CRM"), _row("IB"), _fill("IB")]

    trades, summary = _recon(rows)  # PC is live but has nothing

    [gap] = [g for g in _placeholders(trades) if g.txn_type == "execution"]
    assert gap.system == "PC"
    assert gap.missing_from == ["CRM", "IB"]
    assert (gap.qty, gap.price, gap.fee) == (None, None, None)
    # no PC order exists, so the placeholder hangs off a stand-in PC order
    [stand_in] = [g for g in _placeholders(trades) if g.txn_type == "order"]
    assert stand_in.system == "PC" and stand_in.executions == [gap]
    assert gap.trade_ref == trades[0].ref
    assert summary.missing_by_system == {"CRM": 0, "IB": 0, "PC": 1}
    assert {g.ref for g in (gap, stand_in)} == set(summary.missing_rows)
    # the real fills and their orders are broken, and so is the trade
    assert all(f.missing_from == ["PC"] for f in _fills(trades))
    assert _order(trades[0], "CRM").breaks == ["missing"]
    assert trades[0].breaks == ["missing"] and trades[0].missing_from == ["PC"]


def test_a_missing_fill_goes_under_the_existing_order_of_that_system() -> None:
    rows = [_row("CRM"), _fill("CRM"), _row("IB"), _fill("IB"), _row("PC")]

    trades, _ = _recon(rows)

    pc = _order(trades[0], "PC")
    assert [e.missing for e in pc.executions] == [True]
    assert [o for o in _placeholders(trades) if o.txn_type == "order"] == []
    assert pc.breaks == ["missing"]


def test_ib_manual_trade_is_reported_missing_on_pc_not_suppressed() -> None:
    """ActivityMonitor manual trades reach IB/CRM without passing through PC."""
    trades, summary = _recon([_row("IB"), _fill("IB"), _row("CRM"), _fill("CRM")])

    assert all(f.missing_from == ["PC"] for f in _fills(trades))
    assert summary.missing_by_system["PC"] == 1


def test_missing_by_system_counts_fill_groups_not_rows() -> None:
    """Two survivors of one absent counterpart are ONE missing fill."""
    trades, summary = _recon([_fill("PC"), _fill("CRM")])

    assert len([f for f in _fills(trades) if f.missing_from]) == 2
    assert summary.missing_by_system["IB"] == 1


def test_orders_without_fills_are_never_a_break_or_missing() -> None:
    """An order-grain-only day (or an order no source filled) has nothing to compare."""
    trades, summary = _recon([_row("CRM"), _row("PC")])

    assert all(not n.breaks and not n.missing_from for n in _nodes(trades))
    assert _placeholders(trades) == []
    assert summary.missing_by_system == {"CRM": 0, "IB": 0, "PC": 0}


# --- PC link -------------------------------------------------------------------


def test_pc_only_and_unlinked_fills_get_the_link_break() -> None:
    rows = [
        _row("PC"),
        _fill("PC", key=None, link="pc_only"),
        _fill("PC", key=None, link="unlinked"),
    ]

    trades, summary = _recon(rows)

    fills = _fills(trades)
    assert all("link" in f.breaks for f in fills)
    assert summary.by_field["link"] == 2
    assert sorted(summary.unlinked_pc_rows) == sorted(f.ref for f in fills)
    # the other systems get placeholders; the IB side is not guessed
    assert summary.missing_by_system == {"CRM": 2, "IB": 2, "PC": 0}
    assert _order(trades[0], "PC").breaks == ["link", "missing"]
    assert trades[0].breaks == ["link", "missing"]


def test_a_linked_pc_fill_is_not_in_unlinked_pc_rows() -> None:
    _, summary = _recon(_trio())

    assert summary.unlinked_pc_rows == []


# --- status: PC cancels --------------------------------------------------------


def test_zero_fill_pc_cancel_is_never_broken() -> None:
    trades, summary = _recon([_row("PC", status="Canceled", qty=Decimal("0"), price=None)])

    node = _nodes(trades)[0]
    assert node.missing_from == [] and node.breaks == []
    assert trades[0].breaks == []
    assert summary.broken_rows == [] and summary.missing_rows == []


def test_an_ib_fill_on_a_pc_cancelled_order_shows_pc_missing() -> None:
    rows = [
        _row("PC", status="Canceled", qty=Decimal("0"), price=None, group_ref="p1"),
        _row("IB"),
        _fill("IB"),
    ]

    trades, summary = _recon(rows, {"IB", "PC"})

    cancel = _order(trades[0], "PC")
    assert cancel.executions == [] and cancel.breaks == []  # the cancel itself stays clean
    [gap] = [g for g in _placeholders(trades) if g.txn_type == "execution"]
    assert gap.system == "PC"
    assert summary.missing_by_system == {"IB": 0, "PC": 1}
    assert trades[0].breaks == ["missing"]


# --- references ---------------------------------------------------------------


def test_every_summary_reference_resolves_to_a_node_and_refs_are_unique() -> None:
    rows = _trio()
    next(r for r in rows if r.system == "IB" and r.txn_type == "execution").exchange = "AMEX"
    rows.append(_fill("PC", key=None, link="unlinked", group_ref="g2"))
    trades, summary = _recon(rows)

    refs = [n.ref for t in trades for o in t.orders for n in (o, *o.executions)]
    assert len(refs) == len(set(refs))
    assert set(summary.broken_rows) <= set(refs)
    assert set(summary.missing_rows) <= set(refs)
    assert set(summary.unlinked_pc_rows) <= set(refs)
    assert summary.broken_rows and summary.missing_rows


def test_ref_formats() -> None:
    trades, _ = _recon([_row("CRM"), _fill("CRM"), _row("IB")], {"CRM", "IB"})

    t = trades[0]
    assert t.ref == trade_ref(("U17935787", "SPY260828C00774000", date(2026, 8, 11), "BUY"))
    assert t.ref.startswith("T|U17935787|")
    assert _order(t, "CRM").ref == order_ref("CRM", "g1") == "O|CRM|g1"
    assert _order(t, "CRM").executions[0].ref == "E|CRM|g1|0"
    [gap] = _placeholders(trades)  # IB has the order but no fill -> placeholder fill
    assert gap.ref.startswith(f"E|IB|missing|{t.ref}|")


def test_placeholders_do_not_move_the_trade_totals() -> None:
    trades, _ = _recon([_row("CRM"), _fill("CRM"), _row("PC"), _fill("PC")])

    assert set(trades[0].by_system) == {"CRM", "PC"}  # no IB key invented
    assert trades[0].by_system["CRM"].qty == Decimal("1")


# --- degradation guard --------------------------------------------------------


def test_a_single_live_source_reconciles_nothing() -> None:
    rows = [_row("PC"), _fill("PC", key=None, link="unlinked")]
    trades, summary = _recon(rows, {"PC"})

    assert all(not n.breaks and not n.missing_from for n in _nodes(trades))
    assert _placeholders(trades) == []
    assert summary.missing_by_system == {}
    assert summary.unlinked_pc_rows == []


def test_a_degraded_source_is_never_reported_missing() -> None:
    """IB unconfigured must read identically to a CRM+PC-only day."""
    trades, summary = _recon([_fill("CRM"), _fill("PC")], {"CRM", "PC"})

    assert all(not n.missing_from for n in _nodes(trades))
    assert "IB" not in summary.missing_by_system
    assert summary.missing_rows == []
