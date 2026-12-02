"""CRM ib_difference contract: the kit's _ib_difference_v1 cross-field rules, registered into the shared checker.

Ported from the kit's check_records.py (contract v1.2). The machinery lives in `app.core.crm_contract`.
"""
from __future__ import annotations

from app.core.crm_contract import FORMATS, Add, Context, Format, _instrument

SIDES = {"missing_at_ib": ("ib_has", "pc_has"), "missing_in_pc": ("pc_has", "ib_has")}   # kind: (must be null, set)
NEEDS_INSTRUMENT = {"missing_at_ib", "missing_in_pc", "price_differs", "position_differs"}


def _ib_difference_v1(doc: dict, ctx: Context, err: Add, warn: Add) -> None:
    items = doc["differences"]
    if doc["difference_count"] != len(items):
        err("count.mismatch", "document.difference_count", f"{doc['difference_count']} but {len(items)} are listed")
    seen = set()
    known = ctx.known_differences or {}
    for i, d in enumerate(items):
        where = f"document.differences[{i}]"
        if d["difference_id"] in seen:
            err("id.duplicate", f"{where}.difference_id", f"{d['difference_id']!r} is listed twice")
        seen.add(d["difference_id"])
        if d["trade_date"] > doc["trade_date"]:
            err("difference.trade_date", f"{where}.trade_date", "after the trade date checked")
        if d["status"] == "resolved" and not d.get("resolution"):
            err("difference.needs_resolution", f"{where}.resolution", "needed when status is resolved")
        if d["pc_has"] is None and d["ib_has"] is None:
            err("difference.sides", where, "pc_has and ib_has can't both be null")
        elif d["kind"] in SIDES:
            null_one, set_one = SIDES[d["kind"]]
            if d[null_one] is not None or d[set_one] is None:
                err("difference.sides", where, f"{d['kind']} needs {null_one} null and {set_one} set")
        elif d["kind"] == "split_differs" and (d["pc_has"] is None or d["ib_has"] is None):
            err("difference.sides", where, "split_differs needs both pc_has and ib_has")
        if d["kind"] in NEEDS_INSTRUMENT and not d.get("instrument"):
            err("difference.needs_instrument", f"{where}.instrument", f"needed for {d['kind']}")
        if d["kind"] == "split_differs" and not d.get("order_ref"):
            err("difference.needs_order_ref", f"{where}.order_ref", "needed for split_differs")
        _instrument(d.get("instrument"), f"{where}.instrument", err)
        if not any(d.get(k) for k in ("order_ref", "ib_trade_id", "ib_exec_id")):
            warn("difference.no_reference", where, "no order_ref, ib_trade_id or ib_exec_id")
        if ctx.accounts is not None and d["ib_account"] not in ctx.accounts:
            warn("account.not_under_master", f"{where}.ib_account", f"{d['ib_account']} isn't a sub-account PC knows")
        before = known.get(d["difference_id"])
        if before and tuple(before) != (d["trade_date"], d["ib_account"], d["kind"]):
            warn("difference.id_changed", f"{where}.difference_id",
                 "seen before with another trade date, account or kind")


FORMATS[("ib_difference", "1.0")] = Format("ib_difference_v1.0.schema.json", _ib_difference_v1)
