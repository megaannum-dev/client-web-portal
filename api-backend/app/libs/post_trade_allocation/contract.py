"""CRM post-trade-allocation contract: the PTA cross-field rules (kit _post_trade_v1), registered into the shared checker.

The machinery lives in `app.core.crm_contract`; the names callers used from here are re-exported.
"""
from __future__ import annotations

from app.core.crm_contract import (  # noqa: F401  (re-exported for callers and tests)
    FORMATS, MAX_LINES, SCHEMA_DIR, SKIPPED_WHEN_UNSIGNED, US_HOLIDAYS,
    Add, Context, Format, Issue, _instrument, check_issues, status_of,
)
from app.core.signing import body_sha256, canonical_body  # noqa: F401


def _post_trade_v1(doc: dict, ctx: Context, err: Add, warn: Add) -> None:
    fills = doc["fills"]
    if doc["fill_count"] != len(fills):
        err("count.mismatch", "document.fill_count", f"{doc['fill_count']} but {len(fills)} lines are listed")
    v, prev = doc["version"], ctx.previous
    if v == 1 and doc["supersedes"] is not None:
        err("supersedes.missing", "document.supersedes", "must be null for version 1")
    if v > 1 and doc["supersedes"] is None:
        err("supersedes.missing", "document.supersedes", "must name the CRM's previous version for version 2 on")
    if prev is not None:
        if v <= prev["version"]:
            err("version.not_higher", "document.version", f"{v} is not higher than the accepted {prev['version']}")
        else:
            if v > prev["version"] + 1:
                warn("version.gap", "document.version", f"{v} after the accepted {prev['version']}")
            if doc["supersedes"] != prev["report_id"]:
                warn("supersedes.not_last", "document.supersedes", f"not the accepted version {prev['version']}")
    elif v > 1:
        warn("version.gap", "document.version", f"{v}, but no earlier version was accepted for the day")
    seen = set()
    for i, f in enumerate(fills):
        where = f"document.fills[{i}]"
        key = (f["ib_account"], f["ib_trade_id"])
        if key in seen:
            err("id.duplicate", f"{where}.ib_trade_id", f"{f['ib_trade_id']!r} is listed twice for {f['ib_account']}")
        seen.add(key)
        if f["ib_trade_date"] != doc["trade_date"]:
            err("fill.trade_date", f"{where}.ib_trade_date", f"{f['ib_trade_date']} is not the document's trade_date")
        if f["line_type"] == "execution":
            if f["ib_exec_id"] is None or f["executed_at"] is None or f["price"] <= 0:
                err("fill.execution_incomplete", where, "an execution needs ib_exec_id, executed_at and a price above 0")
            if f["order_ref"] is None:
                warn("fill.no_order_ref", f"{where}.order_ref", "none, so it can't be matched to PC's split")
        if ctx.accounts is not None and f["ib_account"] not in ctx.accounts:
            warn("account.not_under_master", f"{where}.ib_account", f"{f['ib_account']} isn't a sub-account PC knows")
        _instrument(f["instrument"], f"{where}.instrument", err)
    if not doc["complete"]:
        warn("booking.provisional", "document.complete", "false: a provisional booking")


# default date_rule = refuse_after_today, i.e. the original date.after_today check
FORMATS[("post_trade_allocation", "1.0")] = Format("post_trade_allocation_v1.0.schema.json", _post_trade_v1)
