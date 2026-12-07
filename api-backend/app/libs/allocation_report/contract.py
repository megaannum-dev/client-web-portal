"""CRM allocation-report contract: the cross-field rules (kit check_allocation), registered into the shared checker.

Messages never echo document values (amounts, account ids, model codes); the path says where.
"""
from __future__ import annotations

import datetime as dt
from collections import defaultdict
from decimal import Decimal

from app.core.crm_contract import (  # noqa: F401  (re-exported for callers and tests)
    FORMATS, Add, Context, Format, Issue, check_issues, status_of,
)

# ponytail: mirrors the kit's models.json (model -> minimum capital per account); keep in step with PC's models.json
PC_MODELS = {"DIV": Decimal("500000")}

TRADING = {"new", "active", "adding"}       # statuses that take new entries
VALUE_FLOOR = Decimal("0.90")               # account value below 90% of capital -> warning
DAY_CHANGE = Decimal("0.25")                # a model's capital moving more than 25% -> warning


def refuse_before_today(day: dt.date, doc: dict, ctx: Context, err: Add) -> None:
    if ctx.today and day < ctx.today:
        err("date.before_today", "document.trade_date", "the trade date is in the past")


def _money(x) -> Decimal:
    return Decimal(str(x))


def _allocation_v1(doc: dict, ctx: Context, err: Add, warn: Add) -> None:
    if doc["prepared_by"] == doc["approved_by"]:
        err("staff.same_person", "document.approved_by", "must be a different person from prepared_by")

    models: dict = {}
    for i, m in enumerate(doc["models"]):
        code = m["model_code"]
        if code in models:
            err("model.duplicate", f"document.models[{i}].model_code", "model listed twice")
        if code not in PC_MODELS:
            err("model.unknown", f"document.models[{i}].model_code", "not an agreed model, or its minimum is not set yet")
        models[code] = (i, m)

    seen = set()
    by_model = defaultdict(lambda: [Decimal(0), 0])
    for i, a in enumerate(doc["accounts"]):
        where = f"document.accounts[{i}]"
        key = (a["ib_account"], a["model_code"])
        if key in seen:
            err("id.duplicate", f"{where}.ib_account", "listed twice for the same model")
        seen.add(key)
        if a["model_code"] not in models:
            err("model.not_listed", f"{where}.model_code", "not in this document's models list")
            continue
        if ctx.accounts is not None and a["ib_account"] not in ctx.accounts:
            err("account.not_under_master", f"{where}.ib_account", "not a sub-account under our master")
        capital = _money(a["capital_usd"])
        by_model[a["model_code"]][0] += capital
        by_model[a["model_code"]][1] += 1
        if a["status"] in TRADING:
            if not a["mandate_ok"]:
                err("mandate.missing", f"{where}.mandate_ok", "a trading status needs the discretionary mandate in order")
            minimum = PC_MODELS.get(a["model_code"])
            if minimum is not None and capital < minimum:
                err("capital.below_minimum", f"{where}.capital_usd", "below the model minimum")
            if capital > 0 and _money(a["account_value_usd"]) < VALUE_FLOOR * capital:
                warn("value.below_capital", f"{where}.account_value_usd",
                     "value at IB is below 90% of its capital; a person decides before sizes change")
            if not a["permissions"]:
                warn("permissions.empty", f"{where}.permissions", "IB lets this account trade nothing; it will be skipped")
        elif a["status"] in ("redeeming", "frozen"):
            warn("status.no_new_entries", f"{where}.status", "no new entries; exits need the PM's approval")
        if a["effective_from"] > doc["trade_date"]:      # ISO dates (schema pattern) compare as strings
            warn("account.not_effective_yet", f"{where}.effective_from", "effective after this trade date; not traded yet")

    for code, (i, m) in models.items():
        cap, cnt = by_model.get(code, (Decimal(0), 0))
        if abs(cap - _money(m["capital_total_usd"])) > Decimal("0.005"):
            err("model.total_mismatch", f"document.models[{i}].capital_total_usd", "does not match the sum of its accounts")
        if cnt != m["account_count"]:
            err("model.count_mismatch", f"document.models[{i}].account_count", "does not match the number of its accounts")

    prev = ctx.previous
    if prev is not None:
        seq, pseq = doc["sequence"], prev.get("sequence", 0)
        if seq <= pseq:
            err("sequence.not_higher", "document.sequence", "does not follow the last accepted report")
        elif seq > pseq + 1:
            warn("sequence.gap", "document.sequence", "jumped past the next number after the last accepted report")
        if doc["report_id"] == prev.get("report_id"):
            err("report_id.reused", "document.report_id", "same as the last accepted report (a resend is ignored)")
        prev_caps = {m["model_code"]: _money(m["capital_total_usd"]) for m in prev.get("models", [])}
        for code, (i, m) in models.items():
            p, where = prev_caps.get(code), f"document.models[{i}]"
            if p is None:
                warn("model.new", where, "new model since the last report; needs a second approver")
            elif p > 0 and abs(_money(m["capital_total_usd"]) - p) / p > DAY_CHANGE:
                warn("model.capital_moved", f"{where}.capital_total_usd",
                     "capital moved more than 25% since the last report; needs a second approver")


FORMATS[("allocation_report", "1.0")] = Format("allocation_report_v1.0.schema.json", _allocation_v1,
                                               date_rule=refuse_before_today)
