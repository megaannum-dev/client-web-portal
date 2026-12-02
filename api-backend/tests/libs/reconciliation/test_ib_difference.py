"""ib_difference builder: stable ids across checks, only new or changed differences re-sent."""
import copy
from datetime import datetime, timezone

from app.core import crm_contract as c
from app.libs.reconciliation import contract  # noqa: F401  registers ("ib_difference", "1.0")
from app.libs.reconciliation import ib_difference as ib

PTA = {"trade_date": "2026-11-16", "version": 2,
       "source": {"ib_report_kind": "flex_trade_confirmation", "ib_report_date": "2026-11-16"}}
INSTRUMENT = {"ib_conid": 123456, "asset_category": "STK", "symbol": "XYZ", "currency": "USD", "multiplier": 1}


def _found(exec_id="e1", kind="missing_in_pc", qty=100, account="U9990001"):
    return {"trade_date": "2026-11-16", "status": "open", "kind": kind, "ib_account": account,
            "pc_has": None, "ib_has": {"quantity": qty}, "ib_exec_id": exec_id, "instrument": dict(INSTRUMENT)}


def _earlier(*diffs):
    return {"differences": list(diffs)}


def test_new_differences_are_numbered_from_one():
    out = ib.assign_ids([_found("e1"), _found("e2")], [])
    assert [d["difference_id"] for d in out] == ["D-20261116-0001", "D-20261116-0002"]


def test_unchanged_difference_is_not_resent():
    first = ib.assign_ids([_found("e1")], [])
    assert ib.assign_ids([_found("e1")], [_earlier(*first)]) == []


def test_changed_difference_keeps_its_id():
    first = ib.assign_ids([_found("e1", qty=100)], [])
    again = ib.assign_ids([_found("e1", qty=90)], [_earlier(*first)])
    assert [(d["difference_id"], d["ib_has"]) for d in again] == [("D-20261116-0001", {"quantity": 90})]


def test_new_ids_continue_after_the_highest_issued():
    first = ib.assign_ids([_found("e1"), _found("e2")], [])
    out = ib.assign_ids([_found("e1"), _found("e3")], [_earlier(*first)])
    assert [d["difference_id"] for d in out] == ["D-20261116-0003"]


def test_same_fill_other_kind_is_a_new_difference():
    first = ib.assign_ids([_found("e1", kind="price_differs")], [])
    out = ib.assign_ids([_found("e1", kind="commission_differs")], [_earlier(*first)])
    assert out[0]["difference_id"] == "D-20261116-0002"


def test_rows_without_ids_dedupe_identical_twins():
    twin = _found(exec_id=None, kind="other")
    assert len(ib.assign_ids([twin, copy.deepcopy(twin)], [])) == 1


def test_known_differences_map():
    first = ib.assign_ids([_found("e1")], [])
    assert ib.known_differences([_earlier(*first)]) == {
        "D-20261116-0001": ("2026-11-16", "U9990001", "missing_in_pc")}


def test_built_document_passes_the_contract_including_empty():
    now = datetime(2026, 11, 17, 9, 0, tzinfo=timezone.utc)
    for diffs in ([], ib.assign_ids([_found("e1")], [])):
        doc = ib.build(diffs, pta_doc=PTA, fa_master="F9990000", now=now)
        assert doc["post_trade_version"] == 2 and doc["difference_count"] == len(diffs)
        doc["integrity"] = {"body_sha256": c.body_sha256(doc)}
        errors, warnings = c.check_issues(doc, c.Context(fa_master="F9990000"), signed=False)
        assert errors == [] and warnings == []
