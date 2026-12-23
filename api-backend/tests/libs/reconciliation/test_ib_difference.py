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


def test_assign_ids_and_resolutions_closes_vanished_open_break():
    now = datetime(2026, 11, 17, 9, 0, tzinfo=timezone.utc)
    item = {
        **_found("e1"),
        "order_ref": "ord-1",
        "ib_order_id": 42,
        "ib_trade_id": "t-e1",
        "side": "BUY",
        "currency": "USD",
    }
    first = ib.assign_ids_and_resolutions([item], [])
    assert len(first) == 1 and first[0]["status"] == "open"

    resolved = ib.assign_ids_and_resolutions([], [_earlier(*first)], resolution_code="crm_corrected")
    assert len(resolved) == 1
    row = resolved[0]
    assert row["difference_id"] == first[0]["difference_id"]
    assert row["status"] == "resolved"
    assert row["resolution"] == "crm_corrected"
    for field in ("trade_date", "kind", "ib_account", "pc_has", "ib_has", "instrument",
                  "order_ref", "ib_order_id", "ib_trade_id", "ib_exec_id", "side", "currency"):
        assert row[field] == first[0][field]

    doc = ib.build(resolved, pta_doc=PTA, fa_master="F9990000", now=now)
    doc["integrity"] = {"body_sha256": c.body_sha256(doc)}
    errors, warnings = c.check_issues(doc, c.Context(fa_master="F9990000"), signed=False)
    assert errors == [] and warnings == []

    # Also verify raised_in_error is valid under the contract.
    err_resolved = ib.assign_ids_and_resolutions([], [_earlier(*first)], resolution_code="raised_in_error")
    assert err_resolved[0]["resolution"] == "raised_in_error"
    doc2 = ib.build(err_resolved, pta_doc=PTA, fa_master="F9990000", now=now)
    doc2["integrity"] = {"body_sha256": c.body_sha256(doc2)}
    errors2, warnings2 = c.check_issues(doc2, c.Context(fa_master="F9990000"), signed=False)
    assert errors2 == [] and warnings2 == []


def test_assign_ids_and_resolutions_does_not_reemit_already_resolved():
    first = ib.assign_ids_and_resolutions([_found("e1")], [])
    second = ib.assign_ids_and_resolutions([], [_earlier(*first)], resolution_code="crm_corrected")
    assert len(second) == 1 and second[0]["status"] == "resolved"
    third = ib.assign_ids_and_resolutions([], [_earlier(*first), _earlier(*second)])
    assert third == []


def test_assign_ids_and_resolutions_reopens_resolved_break():
    first = ib.assign_ids_and_resolutions([_found("e1")], [])
    second = ib.assign_ids_and_resolutions([], [_earlier(*first)], resolution_code="crm_corrected")
    reopened = ib.assign_ids_and_resolutions([_found("e1")], [_earlier(*first), _earlier(*second)])
    assert len(reopened) == 1
    assert reopened[0]["difference_id"] == first[0]["difference_id"]
    assert reopened[0]["status"] == "open"
    assert "resolution" not in reopened[0]

    # While open and unchanged, subsequent check emits nothing.
    unchanged = ib.assign_ids_and_resolutions(
        [_found("e1")], [_earlier(*first), _earlier(*second), _earlier(*reopened)]
    )
    assert unchanged == []

    # Disappearing again resolves it once more with the same difference_id.
    closed_again = ib.assign_ids_and_resolutions(
        [], [_earlier(*first), _earlier(*second), _earlier(*reopened)], resolution_code="raised_in_error"
    )
    assert len(closed_again) == 1
    assert closed_again[0]["difference_id"] == first[0]["difference_id"]
    assert closed_again[0]["status"] == "resolved"
    assert closed_again[0]["resolution"] == "raised_in_error"
