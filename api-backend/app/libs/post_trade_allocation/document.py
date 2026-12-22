"""Build a post_trade_allocation document from Flex Trade-Confirm rows.

The vendored JSON schema decides the document's shape: keys and their order, type coercion, nullability. Only the
Flex column -> field mapping (MAPPINGS) is code. Pure: no DB, no settings. Never raises on bad data: a value that
won't parse becomes None and `contract.check_issues` flags it.
"""
from __future__ import annotations

import json
import uuid
from collections.abc import Callable, Iterable
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from app.core.signing import sign
from app.libs.post_trade_allocation import contract
from app.libs.reconciliation.sources._transform import parse_day, parse_flex_ts

Source = Callable[[str], Any]


# ---- schema-driven shaping -----------------------------------------------------------------------------------------

def _types(node: dict) -> list[str]:
    t = node.get("type")
    return list(t) if isinstance(t, list) else [t]


def _coerce(value: Any, base: str) -> Any:
    try:
        if value is None:
            return None
        if base == "boolean":
            return bool(value)
        if base == "string":
            return str(value).strip() or None
        if base in ("integer", "number"):
            d = Decimal(str(value).strip()) if not isinstance(value, Decimal) else value
            if not d.is_finite():
                return None
            if base == "integer":
                return int(d) if d == d.to_integral() else None
            return json.loads(format(d, "f"))       # a JSON number that equals the IB decimal
    except Exception:       # noqa: BLE001 - bad data is None, the checker reports it
        return None
    return value


def shape(node: dict, source: Source, path: str = "") -> Any:
    """Walk a JSON-schema node: objects in schema order, leaves from `source(path)` coerced to the schema type."""
    types = _types(node)
    if "object" in types:
        out: dict = {}
        required = set(node.get("required", ()))
        for key, child in node.get("properties", {}).items():
            value = shape(child, source, f"{path}.{key}" if path else key)
            if value is None and "null" not in _types(child) and key not in required:
                continue                            # absent optional field
            out[key] = value
        return out
    try:
        raw = source(path)
    except Exception:       # noqa: BLE001
        raw = None
    if "array" in types:
        return raw                                  # the caller built it with shape_array
    base = next((t for t in types if t != "null"), None)
    return _coerce(raw, base)


def shape_array(items_node: dict, rows: Iterable, row_source: Callable[[Any], Source]) -> list:
    return [shape(items_node, row_source(r)) for r in rows]


# ---- Flex column -> field mapping (the only hand-written part) -----------------------------------------------------

def _codes(r: dict) -> list[str]:
    return [t.strip() for t in (r.get("code") or "").split(";") if t.strip()]


_LINE_TYPES = {"Ep": "expiration", "Ex": "exercise", "MEx": "exercise", "A": "assignment"}


def _line_type(r: dict) -> str:
    for t in _codes(r):
        if t in _LINE_TYPES:
            return _LINE_TYPES[t]
    return "execution"


def _exec_only(f: Callable[[dict], Any]) -> Callable[[dict], Any]:
    return lambda r: f(r) if _line_type(r) == "execution" else None


def _order_id(r: dict) -> int | None:
    v = (r.get("orderID") or "").strip()
    return int(v) if v.isdigit() and int(v) > 0 else None


def _day(key: str) -> Callable[[dict], str | None]:
    return lambda r: d.isoformat() if (d := parse_day(r.get(key))) else None


def _option(f: Callable[[dict], Any]) -> Callable[[dict], Any]:
    return lambda r: f(r) if r.get("assetCategory") in ("OPT", "FOP") else None


MAPPING_V1_0: dict[str, Callable[[dict], Any] | str] = {
    "line_type": _line_type,
    "ib_trade_id": "tradeID",
    "ib_exec_id": _exec_only(lambda r: r.get("execID")),
    "ib_order_id": _order_id,
    "order_ref": "orderReference",
    "ib_account": "accountId",
    "ib_trade_date": _day("tradeDate"),
    "executed_at": _exec_only(lambda r: (t := parse_flex_ts(r.get("dateTime"), None)) and t.isoformat(timespec="seconds")),
    "side": "buySell",
    "quantity": lambda r: abs(Decimal(r["quantity"])),
    "price": lambda r: r.get("price", r.get("tradePrice")),
    "ib_commission": "commission",
    "ib_commission_currency": "commissionCurrency",
    "instrument.ib_conid": "conid",
    "instrument.asset_category": "assetCategory",
    "instrument.symbol": lambda r: r.get("underlyingSymbol") if r.get("assetCategory") in ("OPT", "FOP") else r.get("symbol"),
    "instrument.trading_class": "tradingClass",
    "instrument.currency": "currency",
    "instrument.multiplier": "multiplier",
    "instrument.expiry": lambda r: _day("expiry")(r) if r.get("assetCategory") in ("OPT", "FOP", "FUT") else None,
    "instrument.strike": _option(lambda r: r.get("strike")),
    "instrument.right": _option(lambda r: r.get("putCall")),
}

# a later schema version registers its own mapping here
MAPPINGS = {("post_trade_allocation", "1.0"): MAPPING_V1_0}


def _row_source(mapping: dict) -> Callable[[dict], Source]:
    def for_row(row: dict) -> Source:
        def source(path: str) -> Any:
            m = mapping.get(path)
            return m(row) if callable(m) else row.get(m) if m else None
        return source
    return for_row


# ---- the kit's row filter ------------------------------------------------------------------------------------------

def take(row: dict, master: str) -> bool:
    account = (row.get("accountId") or "").strip()
    return (
        bool((row.get("tradeID") or "").strip())
        and account not in (master, "MULTI")
        and row.get("buySell") in ("BUY", "SELL")
        and row.get("transactionType") != "ExchTradeTransfer"
        and row.get("assetCategory") in ("STK", "OPT", "FUT", "FOP")
        and "Ca" not in _codes(row)
    )


# ---- the document --------------------------------------------------------------------------------------------------

def build(rows: Iterable[dict], *, trade_date: date, fa_master: str, previous: dict | None,
          report_type: str = "post_trade_allocation", schema_version: str = "1.0",
          prepared_by: str = "crm.pta-scheduler", now: datetime | None = None,
          ib_report_kind: str = "flex_trade_confirmation",
          supersedes_report_id: str | None = None) -> dict:
    schema = contract.FORMATS[(report_type, schema_version)].schema
    mapping = MAPPINGS[(report_type, schema_version)]
    items = schema["properties"]["fills"]["items"]
    fills = shape_array(items, [r for r in rows if take(r, fa_master)], _row_source(mapping))
    fills.sort(key=lambda f: (f.get("ib_account") or "", f.get("ib_trade_id") or ""))
    day = trade_date.isoformat()
    values = {
        "schema_version": schema_version,
        "report_type": report_type,
        "report_id": str(uuid.uuid4()),
        "trade_date": day,
        "as_of": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "fa_master": fa_master,
        "prepared_by": prepared_by,
        "source.ib_report_kind": ib_report_kind,
        "source.ib_report_date": day,
        "version": previous["version"] + 1 if previous else 1,
        "supersedes": (
            supersedes_report_id if supersedes_report_id is not None else previous["report_id"]
        ) if previous else None,
        "complete": True,                           # signed = final
        "fill_count": len(fills),
        "fills": fills,
    }
    top = {**schema, "properties": {k: v for k, v in schema["properties"].items() if k != "integrity"}}
    doc = shape(top, values.get)
    return sign(doc)                                # raises SigningUnavailable without a CRM key


_VOLATILE = ("report_id", "as_of", "version", "supersedes", "integrity")


def content_key(doc: dict) -> str:
    """Canonical JSON of the document without its per-version fields: equal keys = nothing new to write."""
    return json.dumps({k: v for k, v in doc.items() if k not in _VOLATILE},
                      sort_keys=True, separators=(",", ":"), ensure_ascii=False)
