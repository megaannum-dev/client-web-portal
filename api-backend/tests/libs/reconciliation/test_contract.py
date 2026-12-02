"""ib_difference contract rules (kit _ib_difference_v1) in the shared checker."""
import copy
import hashlib

import pytest

from app.core import crm_contract as c
from app.libs.reconciliation import contract  # noqa: F401  registers ("ib_difference", "1.0")

# the kit's frozen schema (FORMAT-records section 6, rule 6)
KIT_SCHEMA_SHA256 = "6f928cd74d857dea6243e3f4305c095bcc01ffea4bdab88d4466ce0df9aeba75"
INSTRUMENT = {"ib_conid": 123456, "asset_category": "STK", "symbol": "XYZ", "currency": "USD", "multiplier": 1}


def _diff(**kw):
    d = {"difference_id": "D-20261116-0001", "trade_date": "2026-11-16", "status": "open",
         "kind": "split_differs", "ib_account": "U9990002", "order_ref": "PC-20261116-BK1-0001",
         "ib_order_id": 1234567, "side": "BUY", "instrument": dict(INSTRUMENT),
         "pc_has": {"quantity": 133}, "ib_has": {"quantity": 132}}
    d.update(kw)
    return d


def _doc(*diffs, **kw):
    diffs = list(diffs) if diffs else [_diff()]
    d = {"schema_version": "1.0", "report_type": "ib_difference", "report_id": "8b2d3e4f-5a6b-4c7d-9e8f-012345678abe",
         "trade_date": "2026-11-16", "as_of": "2026-11-17T17:30:00+08:00", "fa_master": "F9990000",
         "prepared_by": "crm.ib-difference",
         "source": {"ib_report_kind": "flex_trade_confirmation", "ib_report_date": "2026-11-16"},
         "post_trade_version": 1, "difference_count": len(diffs), "differences": diffs}
    d.update(kw)
    return d


def _run(d, ctx=None):
    d = copy.deepcopy(d)
    d["integrity"] = {"body_sha256": c.body_sha256(d)}
    errors, warnings = c.check_issues(d, ctx or c.Context(), signed=False)
    return [i.code for i in errors], [i.code for i in warnings]


def test_schema_file_is_the_kits_byte_for_byte():
    path = c.SCHEMA_DIR / "ib_difference_v1.0.schema.json"
    assert hashlib.sha256(path.read_bytes()).hexdigest() == KIT_SCHEMA_SHA256


def test_kit_sample_shape_is_accepted():
    assert _run(_doc()) == ([], [])


def test_empty_day_is_accepted():
    assert _run(_doc(differences=[], difference_count=0)) == ([], [])


@pytest.mark.parametrize("doc, code", [
    (_doc(difference_count=2), "count.mismatch"),
    (_doc(_diff(), _diff()), "id.duplicate"),
    (_doc(_diff(trade_date="2026-11-17")), "difference.trade_date"),
    (_doc(_diff(status="resolved")), "difference.needs_resolution"),
    (_doc(_diff(pc_has=None, ib_has=None)), "difference.sides"),
    (_doc(_diff(kind="missing_at_ib")), "difference.sides"),              # ib_has must be null
    (_doc(_diff(kind="missing_in_pc", pc_has=None, ib_has=None)), "difference.sides"),
    (_doc(_diff(ib_has=None)), "difference.sides"),                       # split_differs needs both
    (_doc(_diff(kind="price_differs", instrument=None)), "difference.needs_instrument"),
    (_doc(_diff(order_ref=None)), "difference.needs_order_ref"),
    (_doc(_diff(instrument={**INSTRUMENT, "asset_category": "OPT"})), "instrument.incomplete"),
])
def test_errors(doc, code):
    errors, _ = _run(doc)
    assert code in errors


def test_resolved_with_code_is_fine():
    assert _run(_doc(_diff(status="resolved", resolution="pc_corrected"))) == ([], [])


def test_no_reference_warns():
    d = _diff(kind="commission_differs", order_ref=None, instrument=None,
              pc_has={"ib_commission": -1.0}, ib_has={"ib_commission": -1.2})
    assert _run(_doc(d)) == ([], ["difference.no_reference"])


def test_unknown_account_warns():
    assert _run(_doc(), c.Context(accounts={"U1111111"})) == ([], ["account.not_under_master"])


def test_id_changed_warns_only_when_the_identity_moved():
    same = c.Context(known_differences={"D-20261116-0001": ("2026-11-16", "U9990002", "split_differs")})
    moved = c.Context(known_differences={"D-20261116-0001": ("2026-11-16", "U9990002", "price_differs")})
    assert _run(_doc(), same) == ([], [])
    assert _run(_doc(), moved) == ([], ["difference.id_changed"])
