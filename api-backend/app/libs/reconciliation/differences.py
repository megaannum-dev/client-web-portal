"""Pure diff of IB's booking of a trade date (our PTA) against PC's rows -> ib_difference rows.

No difference_id here (assigned later). position_differs is never produced: we have no PC
end-of-day positions to compare.
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import Any

PRICE_TOL = Decimal("0.000001")
COMMISSION_TOL = Decimal("0.005")


def _d(x: Any) -> Decimal:
    return x if isinstance(x, Decimal) else Decimal(str(x))


def _num(x: Decimal) -> int | float:
    return int(x) if x == x.to_integral_value() else float(x)


def _row(trade_date, kind, account, pc_has, ib_has, **optional) -> dict:
    row = {
        "trade_date": trade_date,
        "status": "open",
        "kind": kind,
        "ib_account": account,
        "pc_has": pc_has,
        "ib_has": ib_has,
    }
    row.update({k: v for k, v in optional.items() if v is not None})
    return row


def _fill_refs(fill: dict) -> dict:
    return {
        "order_ref": fill.get("order_ref") or None,
        "ib_order_id": fill.get("ib_order_id"),
        "ib_trade_id": fill.get("ib_trade_id"),
        "ib_exec_id": fill.get("ib_exec_id"),
        "side": fill.get("side"),
        "instrument": fill.get("instrument"),
    }


def diff(pta_doc: dict, pc_fills: list[dict], splits: list[dict]) -> list[dict]:
    td = pta_doc["trade_date"]
    fills = [f for f in pta_doc.get("fills", []) if f.get("line_type") == "execution"]
    by_exec = {(f["ib_account"], f["ib_exec_id"]): i for i, f in enumerate(fills) if f.get("ib_exec_id")}
    by_trade = {(f["ib_account"], f["ib_trade_id"]): i for i, f in enumerate(fills) if f.get("ib_trade_id")}
    paired: set[int] = set()
    out: list[dict] = []

    for pc in pc_fills:
        acct = pc["ib_account"]
        # Pair only through a pc_ib_links row of class "pc"; pc_only / no link never pairs.
        if pc.get("link_class") != "pc":
            i = None
        elif pc.get("ib_exec_id"):
            i = by_exec.get((acct, pc["ib_exec_id"]))
        else:
            i = by_trade.get((acct, pc.get("ib_trade_id")))
        if i is None or i in paired:
            # Unpaired PC row.
            inst = pc.get("instrument")
            out.append(
                _row(
                    td,
                    "missing_at_ib" if inst else "other",
                    acct,
                    {"quantity": _num(_d(pc["quantity"]))},
                    None,
                    ib_order_id=pc.get("ib_order_id"),
                    ib_trade_id=pc.get("ib_trade_id"),
                    ib_exec_id=pc.get("ib_exec_id"),
                    side=pc.get("side"),
                    instrument=inst,
                )
            )
            continue
        paired.add(i)
        f = fills[i]
        refs = _fill_refs(f)
        if pc["side"] != f["side"] or _d(pc["quantity"]) != _d(f["quantity"]):
            out.append(
                _row(
                    td, "other", acct,
                    {"quantity": _num(_d(pc["quantity"]))}, {"quantity": _num(_d(f["quantity"]))},
                    **refs,
                )
            )
        if pc.get("price") is not None and abs(_d(pc["price"]) - _d(f["price"])) > PRICE_TOL:
            out.append(
                _row(
                    td, "price_differs", acct,
                    {"price": _num(_d(pc["price"]))}, {"price": _num(_d(f["price"]))},
                    currency=(f.get("instrument") or {}).get("currency"),
                    **refs,
                )
            )
        if f.get("ib_commission_currency") == "USD" and pc.get("fee_usd") is not None:
            pc_comm = -_d(pc["fee_usd"])  # PC fee is a positive charge; IB charge is negative
            if abs(pc_comm - _d(f["ib_commission"])) > COMMISSION_TOL:
                out.append(
                    _row(
                        td, "commission_differs", acct,
                        {"ib_commission": _num(pc_comm)}, {"ib_commission": _num(_d(f["ib_commission"]))},
                        currency="USD",
                        **refs,
                    )
                )

    for i, f in enumerate(fills):
        if i not in paired:
            out.append(
                _row(
                    td, "missing_in_pc", f["ib_account"], None, {"quantity": _num(_d(f["quantity"]))},
                    **_fill_refs(f),
                )
            )

    # split_differs: each account's booked share of an order vs its fair share of the booked total.
    # ponytail: leftover rule for partial fills is unspecified in the kit (slide 7); tolerate < 1 unit, tighten when PC publishes it.
    booked_total: dict[str, Decimal] = defaultdict(Decimal)
    booked_acct: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    side_of: dict[tuple[str, str], str] = {}
    for f in fills:
        ref = f.get("order_ref")
        if ref:
            q = _d(f["quantity"])
            booked_total[ref] += q
            booked_acct[(ref, f["ib_account"])] += q
            side_of.setdefault((ref, f["ib_account"]), f["side"])
    split_total: dict[str, Decimal] = defaultdict(Decimal)
    for s in splits:
        split_total[s["order_ref"]] += _d(s["quantity"])
    for s in splits:
        ref, acct = s["order_ref"], s["ib_account"]
        if ref not in booked_total or not split_total[ref]:
            continue
        fair = _d(s["quantity"]) * booked_total[ref] / split_total[ref]
        booked = booked_acct.get((ref, acct), Decimal(0))
        if abs(booked - fair) >= 1:
            out.append(
                _row(
                    td, "split_differs", acct,
                    {"quantity": _num(fair)}, {"quantity": _num(booked)},
                    order_ref=ref, side=side_of.get((ref, acct)),
                )
            )

    out.sort(key=lambda r: (
        r["ib_account"], r["kind"], r.get("ib_exec_id") or r.get("ib_trade_id") or r.get("order_ref") or ""
    ))
    return out
