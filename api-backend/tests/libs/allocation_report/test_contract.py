import datetime as dt

from app.core.signing import body_sha256
from app.libs.allocation_report import contract as ar
from app.libs.allocation_report.contract import Context, check_issues, status_of
from app.libs.post_trade_allocation import contract as pta  # noqa: F401  (registers the PTA format)

DAY = "2026-12-03"          # a Thursday, not a holiday
TODAY = dt.date(2026, 12, 2)
ACCOUNTS = ["U1000001", "U1000002", "U1000003"]


def _doc():
    return {
        "schema_version": "1.0", "report_type": "allocation_report",
        "report_id": "11111111-1111-4111-8111-111111111111", "sequence": 2,
        "trade_date": DAY, "as_of": "2026-12-02T20:00:00-05:00", "fa_master": "F9999999",
        "prepared_by": "alice", "approved_by": "bob",
        "models": [{"model_code": "DIV", "capital_total_usd": 1500000, "account_count": 3}],
        "accounts": [{
            "ib_account": ib, "client_ref": f"CLI-{n}", "model_code": "DIV", "capital_usd": 500000,
            "account_value_usd": 500000, "status": "active", "effective_from": "2026-12-01",
            "permissions": ["stocks"], "mandate_ok": True, "change": "none",
        } for n, ib in enumerate(ACCOUNTS)],
    }


def _run(mutate=None, **ctx):
    doc = _doc()
    if mutate:
        mutate(doc)
    doc["integrity"] = {"body_sha256": body_sha256(doc)}
    ctx.setdefault("today", TODAY)
    return check_issues(doc, Context(**ctx), signed=False)


def _codes(issues):
    return {i.code for i in issues}


def test_valid_document_is_accepted():
    errors, warnings = _run()
    assert (errors, warnings) == ([], [])
    assert status_of(errors, warnings) == "accepted"


def test_both_formats_registered():
    assert ("allocation_report", "1.0") in ar.FORMATS
    assert ("post_trade_allocation", "1.0") in ar.FORMATS


def test_date_in_the_past():
    errors, _ = _run(today=dt.date(2026, 12, 4))
    assert "date.before_today" in _codes(errors)


def test_same_person():
    errors, _ = _run(lambda d: d.update(approved_by="alice"))
    assert "staff.same_person" in _codes(errors)


def test_model_unknown_and_duplicate():
    def m(d):
        d["models"].append(dict(d["models"][0]))
        d["models"][0]["model_code"] = d["models"][1]["model_code"] = "ZZZ"
        for a in d["accounts"]:
            a["model_code"] = "ZZZ"
    errors, _ = _run(m)
    assert {"model.unknown", "model.duplicate"} <= _codes(errors)


def test_account_model_not_listed():
    errors, _ = _run(lambda d: d["accounts"][0].update(model_code="OTHER"))
    assert "model.not_listed" in _codes(errors)


def test_duplicate_account_model():
    errors, _ = _run(lambda d: d["accounts"][1].update(ib_account=d["accounts"][0]["ib_account"]))
    assert "id.duplicate" in _codes(errors)


def test_account_not_under_master_is_an_error():
    errors, _ = _run(accounts=set(ACCOUNTS[:2]))
    assert [e.path for e in errors if e.code == "account.not_under_master"] == ["document.accounts[2].ib_account"]


def test_mandate_missing():
    errors, _ = _run(lambda d: d["accounts"][0].update(mandate_ok=False))
    assert "mandate.missing" in _codes(errors)


def test_capital_below_minimum():
    def m(d):
        d["accounts"][0]["capital_usd"] = 400000
        d["models"][0]["capital_total_usd"] = 1400000
    errors, _ = _run(m)
    assert _codes(errors) == {"capital.below_minimum"}


def test_total_and_count_mismatch():
    def m(d):
        d["models"][0]["capital_total_usd"] = 1
        d["models"][0]["account_count"] = 2
    errors, _ = _run(m)
    assert {"model.total_mismatch", "model.count_mismatch"} <= _codes(errors)


def test_sequence_and_report_id_against_previous():
    errors, _ = _run(previous=_doc())
    assert {"sequence.not_higher", "report_id.reused"} <= _codes(errors)


def test_value_below_capital_and_empty_permissions():
    def m(d):
        d["accounts"][0]["account_value_usd"] = 400000
        d["accounts"][1]["permissions"] = []
    errors, warnings = _run(m)
    assert errors == []
    assert {"value.below_capital", "permissions.empty"} <= _codes(warnings)


def test_status_no_new_entries_and_not_effective_yet():
    def m(d):
        d["accounts"][0]["status"] = "redeeming"
        d["accounts"][1]["effective_from"] = "2026-12-04"
    errors, warnings = _run(m)
    assert errors == []
    assert {"status.no_new_entries", "account.not_effective_yet"} <= _codes(warnings)


def test_previous_warnings():
    prev = _doc()
    prev["sequence"] = 1
    prev["report_id"] = "22222222-2222-4222-8222-222222222222"
    prev["models"] = [{"model_code": "DIV", "capital_total_usd": 1000000, "account_count": 2}]
    errors, warnings = _run(lambda d: d.update(sequence=3), previous=prev)
    assert errors == []
    assert {"sequence.gap", "model.capital_moved"} <= _codes(warnings)
    prev["models"] = [{"model_code": "OLD", "capital_total_usd": 1, "account_count": 1}]
    _, warnings = _run(previous=prev)
    assert "model.new" in _codes(warnings)


def test_messages_never_echo_values():
    def m(d):
        d["accounts"][0].update(capital_usd=400000, mandate_ok=False, account_value_usd=1000, permissions=[])
        d["models"][0]["capital_total_usd"] = 1
    errors, warnings = _run(m, accounts=set())
    assert errors and warnings
    for i in errors + warnings:
        assert not any(s in i.message for s in ("U100000", "400000", "400,000", "500000", "DIV"))
