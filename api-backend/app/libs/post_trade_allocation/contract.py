"""CRM post-trade-allocation contract: the JSON Schema file judges structure, code judges the cross-field rules.

Ported from the kit's check_records.py / crmfile.py (v1.2). Field definitions live ONLY in the schema files under
`schemas/`; nothing here lists fields. Signature / key verification is not done here (a later unit).
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import jsonschema

MAX_LINES = 10_000                      # fills in one document
SCHEMA_DIR = Path(__file__).parent / "schemas"
SKIPPED_WHEN_UNSIGNED = frozenset({"document.integrity.key_id", "document.integrity.signature"})

# ponytail: the list ends 2027; extend it (and the kit's us_holidays.json) each year or 2028 days pass as trading days
US_HOLIDAYS: frozenset[dt.date] = frozenset(dt.date.fromisoformat(d) for d in (
    "2026-01-01", "2026-01-19", "2026-02-16", "2026-04-03", "2026-05-25", "2026-06-19", "2026-07-03",
    "2026-09-07", "2026-11-26", "2026-12-25",
    "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18", "2027-07-05",
    "2027-09-06", "2027-11-25", "2027-12-24",
))


@dataclass(frozen=True)
class Issue:
    code: str
    path: str
    message: str

    def as_dict(self) -> dict:
        return {"code": self.code, "path": self.path, "message": self.message}


@dataclass
class Context:
    fa_master: str | None = None
    accounts: set | None = None                 # sub-accounts under the master; None skips that warning
    holidays: frozenset = US_HOLIDAYS
    today: dt.date | None = None                # the New York date; a later trade date is refused
    previous: dict | None = None                # the last accepted document for the trade date


# ---- hashing (the bytes the CRM signs) -----------------------------------------------------------------------------

def canonical_body(doc) -> bytes:
    body = {k: v for k, v in doc.items() if k != "integrity"}
    return json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def body_sha256(doc) -> str:
    return hashlib.sha256(canonical_body(doc)).hexdigest()


# ---- format checkers for the schema's "format" keywords (non-strings are the schema's `type` rule's business) ------

def _is_date(v) -> bool:
    if not isinstance(v, str):
        return True
    try:
        dt.date.fromisoformat(v)
    except ValueError:
        return False
    return re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) is not None


def _is_datetime(v) -> bool:
    if not isinstance(v, str):
        return True
    try:
        return dt.datetime.fromisoformat(v).tzinfo is not None
    except ValueError:
        return False


_UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")

_FC = jsonschema.FormatChecker()
_FC.checks("date")(_is_date)
_FC.checks("date-time")(_is_datetime)
_FC.checks("uuid")(lambda v: not isinstance(v, str) or _UUID_RE.match(v) is not None)


# ---- cross-field rules (kit _instrument / _post_trade_v1) ----------------------------------------------------------

Add = Callable[[str, str, str], None]


def _instrument(inst: dict | None, where: str, err: Add) -> None:
    if not inst:
        return
    if inst["asset_category"] in ("OPT", "FOP"):
        missing = [k for k in ("expiry", "strike", "right") if k not in inst]
        if missing:
            err("instrument.incomplete", where, f"an option needs {', '.join(missing)}")
    if inst["asset_category"] == "FUT" and "expiry" not in inst:
        err("instrument.incomplete", where, "a future needs its expiry")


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


# ---- the formats PC accepts ----------------------------------------------------------------------------------------

@dataclass
class Format:
    schema_file: str
    rules: Callable
    _schema: dict | None = field(default=None, repr=False)

    @property
    def schema(self) -> dict:
        if self._schema is None:        # read the file once
            self._schema = json.loads((SCHEMA_DIR / self.schema_file).read_text(encoding="utf-8"))
        return self._schema


FORMATS: dict[tuple[str, str], Format] = {
    ("post_trade_allocation", "1.0"): Format("post_trade_allocation_v1.0.schema.json", _post_trade_v1),
}


# ---- structural check, driven by the schema file -------------------------------------------------------------------

def _path(parts) -> str:
    out = "document"
    for p in parts:
        out += f"[{p}]" if isinstance(p, int) else f".{p}"
    return out


def _structural(doc: dict, schema: dict) -> list[Issue]:
    out: list[Issue] = []
    validator = jsonschema.Draft202012Validator(schema, format_checker=_FC)
    for e in sorted(validator.iter_errors(doc), key=lambda e: _path(e.absolute_path)):
        where = _path(e.absolute_path)
        if e.validator == "required":
            key = e.message.split("'")[1]       # "'key' is a required property"
            out.append(Issue("field.missing", f"{where}.{key}", "required field is missing"))
        elif e.validator == "additionalProperties":
            for key in sorted(set(e.instance) - set(e.schema.get("properties", {}))):
                out.append(Issue("field.unknown", f"{where}.{key}", "not a field of this format"))
        elif e.validator == "type":
            out.append(Issue("field.type", where, f"must be of type {e.validator_value}"))
        else:       # never echo the value (FORMAT-records section 2)
            out.append(Issue("field.value", where, f"fails the schema's {e.validator} rule"))
    return out


def check_issues(doc, ctx: Context, *, signed: bool) -> tuple[list[Issue], list[Issue]]:
    """(errors, warnings) for one document. `signed=False` skips the missing key_id / signature errors."""
    errors: list[Issue] = []
    warnings: list[Issue] = []
    err: Add = lambda code, path, msg: errors.append(Issue(code, path, msg))        # noqa: E731
    warn: Add = lambda code, path, msg: warnings.append(Issue(code, path, msg))     # noqa: E731
    if not isinstance(doc, dict):
        return [Issue("field.type", "document", "must be a JSON object")], warnings
    kind, version = doc.get("report_type"), doc.get("schema_version")
    kinds = sorted({k for k, _ in FORMATS})
    if kind not in kinds:
        return [Issue("type.not_this_table", "document.report_type", f"one of {kinds}")], warnings
    fmt = FORMATS.get((kind, version)) if isinstance(version, str) else None
    if fmt is None:
        versions = sorted(v for k, v in FORMATS if k == kind)
        return [Issue("version.not_accepted", "document.schema_version",
                      f"this {kind} version is not accepted; PC accepts {versions}")], warnings
    fills = doc.get("fills")
    if isinstance(fills, list) and len(fills) > MAX_LINES:
        return [Issue("size.too_large", "document", f"{len(fills):,} lines; at most {MAX_LINES:,} in one document")], warnings
    errors.extend(i for i in _structural(doc, fmt.schema)
                  if signed or i.code != "field.missing" or i.path not in SKIPPED_WHEN_UNSIGNED)
    integrity = doc.get("integrity")
    if isinstance(integrity, dict) and isinstance(integrity.get("body_sha256"), str) \
            and integrity["body_sha256"] != body_sha256(doc):
        err("integrity.hash", "document.integrity.body_sha256", "does not match the document body")
    if any(i.code.startswith("field.") for i in errors):
        return errors, warnings
    day = dt.date.fromisoformat(doc["trade_date"])
    if day.weekday() >= 5 or day in ctx.holidays:
        err("date.not_trading_day", "document.trade_date", f"{doc['trade_date']} is not a US trading day")
    if ctx.today and day > ctx.today:
        err("date.after_today", "document.trade_date", f"{doc['trade_date']} is after today ({ctx.today})")
    if ctx.fa_master and doc["fa_master"] != ctx.fa_master:
        err("master.other", "document.fa_master", "not our master account")
    fmt.rules(doc, ctx, err, warn)
    return errors, warnings


def status_of(errors, warnings) -> str:
    return "rejected" if errors else "accepted_with_warnings" if warnings else "accepted"
