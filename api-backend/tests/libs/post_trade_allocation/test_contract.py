"""Schema-driven post-trade contract checker (U7)."""
import copy
import datetime as dt
import hashlib
from pathlib import Path

from app.libs.post_trade_allocation import contract as c

# the kit's frozen schema (FORMAT-records section 6, rule 6)
KIT_SCHEMA_SHA256 = "c2b69182ea85dbb20b4a2e6d8554990e90ffc8a512aeff1d068d2075adfceedb"
RID1 = "7a1c2d3e-4a5b-4c6d-8e7f-901234567abd"
RID0 = "7a1c2d3e-4a5b-4c6d-8e7f-901234567abc"


def _fill(n=1, **kw):
    f = {
        "line_type": "execution", "ib_trade_id": f"90000000{n}", "ib_exec_id": f"0000e1b2.6750a1c3.01.0{n}",
        "ib_order_id": 1234567, "order_ref": "PC-20261116-BK1-0001", "ib_account": f"U999000{n}",
        "ib_trade_date": "2026-11-16", "executed_at": "2026-11-16T14:31:07+00:00", "side": "BUY",
        "quantity": 100, "price": 187.4, "ib_commission": -1.0, "ib_commission_currency": "USD",
        "instrument": {"ib_conid": 123456, "asset_category": "STK", "symbol": "XYZ", "currency": "USD",
                       "multiplier": 1},
    }
    f.update(kw)
    return f


def _doc(**kw):
    d = {
        "schema_version": "1.0", "report_type": "post_trade_allocation", "report_id": RID1,
        "trade_date": "2026-11-16", "as_of": "2026-11-17T17:30:00+08:00", "fa_master": "F9990000",
        "prepared_by": "crm.booking", "source": {"ib_report_kind": "flex_activity", "ib_report_date": "2026-11-16"},
        "version": 1, "supersedes": None, "complete": True, "fill_count": 2,
        "fills": [_fill(1), _fill(2)],
    }
    d.update(kw)
    return d


def _seal(d):
    d = copy.deepcopy(d)
    d.pop("integrity", None)
    d["integrity"] = {"body_sha256": c.body_sha256(d)}
    return d


def _run(d, *, signed=False, seal=True, ctx=None):
    return c.check_issues(_seal(d) if seal else d, ctx or c.Context(), signed=signed)


def _codes(issues):
    return [i.code for i in issues]


def test_schema_file_is_the_kits_byte_for_byte():
    path = c.SCHEMA_DIR / "post_trade_allocation_v1.0.schema.json"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == KIT_SCHEMA_SHA256


def test_valid_unsigned_document():
    errors, warnings = _run(_doc())
    assert errors == [] and warnings == []
    assert c.status_of(errors, warnings) == "accepted"


def test_signed_reports_missing_key_and_signature():
    errors, _ = _run(_doc(), signed=True)
    assert {(i.code, i.path) for i in errors} == {("field.missing", "document.integrity.key_id"),
                                                  ("field.missing", "document.integrity.signature")}
    assert c.status_of(errors, []) == "rejected"


def test_type_not_this_table():
    assert _codes(_run(_doc(report_type="not_a_report"))[0]) == ["type.not_this_table"]


def test_version_not_accepted_lists_versions():
    errors, _ = _run(_doc(schema_version="9.9"))
    assert _codes(errors) == ["version.not_accepted"] and "1.0" in errors[0].message


def test_size_too_large():
    errors, _ = _run(_doc(fills=[_fill()] * (c.MAX_LINES + 1)))
    assert _codes(errors) == ["size.too_large"]


def test_field_missing_with_nested_path():
    d = _doc()
    del d["fills"][1]["instrument"]["symbol"]
    errors, _ = _run(d)
    assert [(i.code, i.path) for i in errors] == [("field.missing", "document.fills[1].instrument.symbol")]


def test_field_unknown_one_per_extra_key():
    errors, _ = _run(_doc(extra_a=1, extra_b=2))
    assert sorted(i.path for i in errors) == ["document.extra_a", "document.extra_b"]
    assert set(_codes(errors)) == {"field.unknown"}


def test_field_type():
    d = _doc()
    d["fills"][0]["quantity"] = "100"
    errors, _ = _run(d)
    assert [(i.code, i.path) for i in errors] == [("field.type", "document.fills[0].quantity")]


def test_field_value_and_no_value_echo():
    d = _doc()
    d["fills"][0]["ib_account"] = "SECRET-NAME"
    errors, _ = _run(d)
    assert [(i.code, i.path) for i in errors] == [("field.value", "document.fills[0].ib_account")]
    assert "SECRET-NAME" not in errors[0].message


def test_field_value_for_bad_formats():
    for key, bad in (("trade_date", "2026-1-16"), ("as_of", "2026-11-17T17:30:00"), ("report_id", RID1.upper())):
        errors, _ = _run(_doc(**{key: bad}))
        assert ("field.value", f"document.{key}") in [(i.code, i.path) for i in errors], key


def test_integrity_hash():
    d = _seal(_doc())
    d["integrity"]["body_sha256"] = "0" * 64
    assert "integrity.hash" in _codes(_run(d, seal=False)[0])


def test_date_not_trading_day():
    d = _doc(trade_date="2026-11-14", fills=[_fill(1, ib_trade_date="2026-11-14")], fill_count=1)   # a Saturday
    assert _codes(_run(d)[0]) == ["date.not_trading_day"]
    d = _doc(trade_date="2026-11-26", fills=[_fill(1, ib_trade_date="2026-11-26")], fill_count=1)   # Thanksgiving
    assert _codes(_run(d)[0]) == ["date.not_trading_day"]


def test_date_after_today():
    ctx = c.Context(today=dt.date(2026, 11, 13))
    assert _codes(_run(_doc(), ctx=ctx)[0]) == ["date.after_today"]


def test_master_other():
    assert _codes(_run(_doc(), ctx=c.Context(fa_master="F1"))[0]) == ["master.other"]


def test_count_mismatch():
    assert _codes(_run(_doc(fill_count=5))[0]) == ["count.mismatch"]


def test_supersedes_missing():
    assert _codes(_run(_doc(supersedes=RID0))[0]) == ["supersedes.missing"]
    errors, warnings = _run(_doc(version=2, supersedes=None))
    assert _codes(errors) == ["supersedes.missing"] and _codes(warnings) == ["version.gap"]


def test_version_not_higher_gap_and_not_last():
    prev = {"version": 2, "report_id": RID0}
    errors, _ = _run(_doc(), ctx=c.Context(previous=prev))
    assert _codes(errors) == ["version.not_higher"]
    errors, warnings = _run(_doc(version=4, supersedes=RID1), ctx=c.Context(previous=prev))
    assert errors == [] and sorted(_codes(warnings)) == ["supersedes.not_last", "version.gap"]


def test_id_duplicate():
    d = _doc(fills=[_fill(1), _fill(1)])
    assert _codes(_run(d)[0]) == ["id.duplicate"]


def test_fill_trade_date():
    d = _doc(fills=[_fill(1), _fill(2, ib_trade_date="2026-11-13")])
    assert _codes(_run(d)[0]) == ["fill.trade_date"]


def test_fill_execution_incomplete_and_no_order_ref_warning():
    d = _doc(fills=[_fill(1, price=0), _fill(2, order_ref=None)])
    errors, warnings = _run(d)
    assert _codes(errors) == ["fill.execution_incomplete"]
    assert _codes(warnings) == ["fill.no_order_ref"]


def test_account_not_under_master():
    _, warnings = _run(_doc(), ctx=c.Context(accounts={"U9990001"}))
    assert [(w.code, w.path) for w in warnings] == [("account.not_under_master", "document.fills[1].ib_account")]


def test_booking_provisional():
    errors, warnings = _run(_doc(complete=False))
    assert errors == [] and _codes(warnings) == ["booking.provisional"]
    assert c.status_of(errors, warnings) == "accepted_with_warnings"


def test_instrument_incomplete():
    opt = {"ib_conid": 5, "asset_category": "OPT", "symbol": "XYZ", "currency": "USD", "multiplier": 100}
    fut = {**opt, "asset_category": "FUT"}
    d = _doc(fills=[_fill(1, instrument=opt), _fill(2, instrument=fut)])
    errors, _ = _run(d)
    assert _codes(errors) == ["instrument.incomplete", "instrument.incomplete"]
