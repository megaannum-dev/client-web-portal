"""AllocationReportService tests: unified SnapshotViewOut DTO, HKT trading day rules, direct approve + sign, and PC-accepted sequence tracking."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.libs.allocation_report as allocation_report_pkg
from app.core import crm_contract, signing
from app.core.config import get_settings
from app.core.database import Base
from app.core.flex_activity import ActivityAccount, ActivityFacts
from app.core.flex_query import FlexUnavailable
from app.libs.allocation_report import schemas, service as svc
from app.libs.allocation_report.service import AllocationReportService
from app.models.allocation_report import CrmAllocationSnapshot, PcAllocationStatus
from app.models.onboarding import (
    AllotRdmpKind,
    AllotRdmpStatus,
    ClientAllotmentRedemption,
    ClientOnboarding,
    OnboardingStatus,
)
from app.models.pm import ClientIbAccount, ClientSubscription, Model, ModelStatus
from app.models.users import AdminProfile, AdminRole, ClientProfile, Portal, User

TRADE = date(2027, 12, 7)  # Tuesday
SOURCE = date(2027, 12, 6)  # Monday
FA = "F9999999"


def _reset() -> None:
    get_settings.cache_clear()
    signing._active_key.cache_clear()


@pytest.fixture(autouse=True)
def env(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_ROOT", str(tmp_path))
    monkeypatch.setenv("CRM_SIGNING_KEY_ID", "test-key")
    _reset()
    signing.ensure_key("test-key")
    monkeypatch.setattr(svc, "_fa_master", lambda: FA)
    monkeypatch.setattr(svc, "_today_hkt", lambda: TRADE)
    yield
    _reset()


@pytest.fixture
def activity(monkeypatch):
    """Archive state: {day: facts}. Tests add days; anything else is not archived."""
    days: dict[date, ActivityFacts] = {}

    def load(day):
        if day not in days:
            raise FlexUnavailable("not archived")
        return days[day]

    monkeypatch.setattr(svc, "load_activity", load)
    monkeypatch.setattr(svc, "archived_activity_days", lambda: list(days))
    return days


def _facts(day: date, *accounts: str) -> ActivityFacts:
    return ActivityFacts(
        FA, day, tuple(ActivityAccount(a, Decimal("1000000.50")) for a in accounts)
    )


@pytest.fixture
def session():
    eng = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng, expire_on_commit=False)()
    try:
        yield db
    finally:
        db.close()


def _client(db, model, n: int, multiplier: str, books: dict[str, str], *, with_profile: bool = True, active_onboarding: bool = True) -> User:
    user = User(id=uuid.uuid4(), firebase_uid=f"uid-{n}", email=f"c{n}@example.com", portal=Portal.CLIENT)
    db.add(user)
    db.flush()
    if with_profile:
        db.add(ClientProfile(user_id=user.id, client_ref=f"C-{n}ABCDEF", name=f"Client {n}"))
    db.add(ClientSubscription(user_id=user.id, model_id=model.id, multiplier=Decimal(multiplier)))
    for book, ib in books.items():
        db.add(ClientIbAccount(user_id=user.id, model_id=model.id, book=book, ib_account=ib))
    db.add(
        ClientOnboarding(
            user_id=user.id,
            model_id=model.id,
            multiplier=Decimal(multiplier),
            status=OnboardingStatus.ACTIVE if active_onboarding else OnboardingStatus.PENDING_REVIEW,
            id_type="Passport",
            id_number=f"P{n}",
        )
    )
    db.flush()
    return user


@pytest.fixture
def world(session):
    """DIV (size 500k). Client 1: 3 units, books dt + pt (-> 750k each). Client 2: 1 unit."""
    model = Model(
        id=uuid.uuid4(),
        name="Dividend",
        status=ModelStatus.LIVE,
        code="DIV",
        model_size=Decimal("500000"),
        required_books=["dt", "pt"],
        permissions=["stocks", "options"],
    )
    session.add(model)
    session.flush()
    u1 = _client(session, model, 1, "3", {"pt": "U1000002", "dt": "U1000001"})
    u2 = _client(session, model, 2, "1", {"dt": "U1000003"})
    session.commit()
    return model, u1, u2


def _approver(session, uid: str = "alice.pm", *, name: str | None = "Alice PM") -> User:
    user = User(id=uuid.uuid4(), firebase_uid=uid, email=f"{uid}@example.com", portal=Portal.ADMIN)
    session.add(user)
    session.flush()
    session.add(AdminProfile(user_id=user.id, role=AdminRole.PM, name=name))
    session.commit()
    return user


# ---------------------------------------------------------------------------
# 1. Contract deletion & shared crm_contract isolation
# ---------------------------------------------------------------------------


def test_allocation_report_contract_removed_while_other_formats_remain():
    import app.libs.post_trade_allocation.contract  # noqa: F401
    import app.libs.reconciliation.contract  # noqa: F401

    pkg_dir = Path(allocation_report_pkg.__file__).resolve().parent
    assert not (pkg_dir / "contract.py").exists()
    assert ("allocation_report", "1.0") not in crm_contract.FORMATS
    assert ("post_trade_allocation", "1.0") in crm_contract.FORMATS
    assert ("ib_difference", "1.0") in crm_contract.FORMATS
    assert not hasattr(schemas, "IssueOut")


# ---------------------------------------------------------------------------
# 2. Unified SnapshotViewOut & DraftOut wire serialization
# ---------------------------------------------------------------------------


def test_get_draft_out_trading_day_omits_sign_time_and_null_optional_fields(session, world, activity):
    prev_day = date(2027, 12, 3)  # Friday before SOURCE (Monday 2027-12-06)
    activity[prev_day] = _facts(prev_day, "U1000001", "U1000002", "U1000003")
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002")  # U1000003 missing -> value 0.0

    out = AllocationReportService(session).get_draft_out()
    assert out.activityMissing is False
    assert out.nonTradingDay is None
    assert out.draftOpenHkt == "17:00"
    assert out.deadlineHkt == "18:00"
    assert out.snapshotTradeDates == []
    assert out.sourceDay == "2027-12-06"
    assert out.snapshots == []
    assert out.activityDays == ["2027-12-06", "2027-12-03"]
    assert "2026-12-25" in out.usHolidays and "2027-12-24" in out.usHolidays
    assert out.draft is not None

    out_dict = out.model_dump()
    assert set(out_dict.keys()) == {
        "draft",
        "snapshots",
        "activityMissing",
        "nonTradingDay",
        "draftOpenHkt",
        "deadlineHkt",
        "isOpenWindow",
        "snapshotTradeDates",
        "sourceDay",
        "activityDays",
        "usHolidays",
    }
    assert out.isOpenWindow is True
    for forbidden in ("digest", "draftDigest", "prior", "errors", "warnings", "source_day", "latestSnapshot"):
        assert forbidden not in out_dict

    draft_dict = out.draft.model_dump()
    for omitted in ("report_id", "as_of", "approved_by", "approved_by_name", "integrity", "pc", "digest", "draftDigest", "prior", "errors", "warnings", "source_day"):
        assert omitted not in draft_dict

    assert draft_dict["schema_version"] == "1.0"
    assert draft_dict["report_type"] == "allocation_report"
    assert draft_dict["sequence"] == 1
    assert draft_dict["trade_date"] == "2027-12-07"
    assert draft_dict["fa_master"] == FA
    assert draft_dict["prepared_by"] == "crm"
    assert draft_dict["models"] == [
        {"model_code": "DIV", "capital_total_usd": 2_000_000.0, "account_count": 4}
    ]

    by_ib = {a["ib_account"]: a for a in draft_dict["accounts"]}
    assert set(by_ib) == {"U1000001", "U1000002", "U1000003", ""}
    assert by_ib["U1000001"]["capital_usd"] == 750_000.0
    assert by_ib["U1000002"]["capital_usd"] == 750_000.0
    assert by_ib["U1000003"]["capital_usd"] == 250_000.0
    assert by_ib[""]["capital_usd"] == 250_000.0
    assert by_ib["U1000001"]["account_value_usd"] == 1_000_000.5
    assert by_ib["U1000003"]["account_value_usd"] == 0.0
    for acc in draft_dict["accounts"]:
        assert "note" not in acc
        assert "cash_date" not in acc
        assert (acc["status"], acc["change"], acc["effective_from"], acc["mandate_ok"]) == (
            "new",
            "new",
            "2027-12-07",
            True,
        )


def test_default_draft_after_mlk_holiday_uses_previous_trading_friday(session, world, activity, monkeypatch):
    fri = date(2026, 1, 16)
    tue = date(2026, 1, 20)  # Monday 2026-01-19 is MLK Day
    activity[fri] = _facts(fri, "U1000001", "U1000002", "U1000003")
    monkeypatch.setattr(svc, "_today_hkt", lambda: tue)

    out = AllocationReportService(session).get_draft_out(None)
    assert out.nonTradingDay is None
    assert out.activityMissing is False
    assert out.draft is not None
    assert out.draft.trade_date == "2026-01-20"
    assert "report_id" not in out.draft.model_dump()
    assert "pc" not in out.draft.model_dump()


def test_activity_missing_returns_none_draft_but_keeps_existing_snapshots(session, world, activity):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    cached = service.get_draft_out().draft
    assert cached is not None
    row = service.approve(cached, _approver(session))

    activity.clear()
    missing_out = service.get_draft_out()
    assert missing_out.activityMissing is True
    assert missing_out.draft is None
    assert missing_out.nonTradingDay is None
    assert missing_out.draftOpenHkt == "17:00"
    assert missing_out.deadlineHkt == "18:00"
    assert missing_out.sourceDay == SOURCE.isoformat()
    assert missing_out.snapshotTradeDates == [TRADE.isoformat()]
    assert [s.report_id for s in missing_out.snapshots] == [row.report_id]
    assert missing_out.snapshots[0].approved_by_name == "Alice PM"
    snap_dump = missing_out.snapshots[0].model_dump()
    assert "pc" in snap_dump and snap_dump["pc"] is None


# ---------------------------------------------------------------------------
# 3. Weekend & US Holiday HKT rules (never advance to a future trade date)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "non_trading",
    [
        date(2027, 12, 24),  # US holiday (Christmas Eve observed)
        date(2027, 12, 5),   # Sunday
    ],
)
def test_non_trading_day_returns_no_draft_and_blocks_approve(session, world, activity, monkeypatch, non_trading):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    cached = service.get_draft_out(TRADE).draft
    assert cached is not None

    # Explicit non-trading trade_date query
    explicit_out = service.get_draft_out(non_trading)
    assert explicit_out.draft is None
    assert explicit_out.snapshots == []
    assert explicit_out.activityMissing is False
    assert explicit_out.nonTradingDay == non_trading.isoformat()
    assert explicit_out.sourceDay is None

    # Default (trade_date=None) when HKT today is weekend/holiday: never advances to future date
    monkeypatch.setattr(svc, "_today_hkt", lambda: non_trading)
    today_out = service.get_draft_out(None)
    assert today_out.draft is None
    assert today_out.snapshots == []
    assert today_out.activityMissing is False
    assert today_out.nonTradingDay == non_trading.isoformat()
    assert today_out.sourceDay is None

    approver = _approver(session)
    with pytest.raises(HTTPException) as exc:
        service.approve(cached, approver)
    assert exc.value.status_code == 409
    assert session.query(CrmAllocationSnapshot).count() == 0


# ---------------------------------------------------------------------------
# 4. Capital splitting with model.model_size & uncoded live models
# ---------------------------------------------------------------------------


def test_capital_split_uses_model_size_skips_none_or_below_min_and_keeps_empty_code(session, activity):
    custom = Model(
        id=uuid.uuid4(),
        name="Custom Strategy",
        status=ModelStatus.LIVE,
        code="CUSTOM",
        model_size=Decimal("300000"),
        required_books=["dt", "pt"],
        permissions=["futures"],
    )
    no_size = Model(
        id=uuid.uuid4(),
        name="Unsized",
        status=ModelStatus.LIVE,
        code="NOSIZE",
        model_size=None,
        permissions=["stocks"],
    )
    zero_size = Model(
        id=uuid.uuid4(),
        name="Zero Sized",
        status=ModelStatus.LIVE,
        code="ZERO0",
        model_size=Decimal("0"),
        permissions=["stocks"],
    )
    uncoded = Model(
        id=uuid.uuid4(),
        name="Uncoded Live",
        status=ModelStatus.LIVE,
        code=None,
        model_size=Decimal("200000"),
        permissions=[],
    )
    session.add_all([custom, no_size, zero_size, uncoded])
    session.flush()

    # Custom: 3 * 300k = 900k across dt + pt -> even split 450k each
    _client(session, custom, 10, "3", {"pt": "U2000002", "dt": "U2000001"})
    # Custom 1 unit across 2 books (Rule 1: per-model min, not per-account) -> 150k each
    _client(session, custom, 11, "1", {"pt": "U2000004", "dt": "U2000003"})
    # Custom below per-model minimum (multiplier < 1) -> skipped
    _client(session, custom, 15, "0.5", {"pt": "U2000009", "dt": "U2000008"})
    # No model_size -> skipped
    _client(session, no_size, 12, "2", {"dt": "U2000005"})
    # model_size <= 0 -> skipped
    _client(session, zero_size, 13, "2", {"dt": "U2000006"})
    # Empty model.code -> surfaced with model_code=""
    _client(session, uncoded, 14, "1", {"dt": "U2000007"}, with_profile=False, active_onboarding=False)
    session.commit()

    activity[SOURCE] = _facts(SOURCE, "U2000001", "U2000002", "U2000003", "U2000004", "U2000007")
    draft = AllocationReportService(session).get_draft_out().draft
    assert draft is not None

    by_ib = {a.ib_account: a for a in draft.accounts}
    assert set(by_ib) == {"U2000001", "U2000002", "U2000003", "U2000004", "U2000007"}
    assert (by_ib["U2000001"].model_code, by_ib["U2000001"].capital_usd) == ("CUSTOM", 450_000.0)
    assert (by_ib["U2000002"].model_code, by_ib["U2000002"].capital_usd) == ("CUSTOM", 450_000.0)
    assert (by_ib["U2000003"].model_code, by_ib["U2000003"].capital_usd) == ("CUSTOM", 150_000.0)
    assert (by_ib["U2000004"].model_code, by_ib["U2000004"].capital_usd) == ("CUSTOM", 150_000.0)
    assert (by_ib["U2000007"].model_code, by_ib["U2000007"].client_ref, by_ib["U2000007"].mandate_ok) == (
        "",
        "",
        False,
    )
    assert [(m.model_code, m.capital_total_usd, m.account_count) for m in draft.models] == [
        ("", 200_000.0, 1),
        ("CUSTOM", 1_200_000.0, 4),
    ]


# ---------------------------------------------------------------------------
# 5. Direct approve of cached SnapshotViewOut (including schema-invalid drafts)
# ---------------------------------------------------------------------------


def test_approve_signs_cached_draft_directly_without_flex_or_schema_gates(session, activity):
    # Prove approve() never touches load_activity() or rebuilds from DB subscriptions
    activity.clear()
    approver = _approver(session, uid="x")

    invalid_draft = schemas.SnapshotViewOut(
        sequence=99,  # ignored; recomputed from latest_accepted_snapshot
        trade_date=TRADE.isoformat(),
        fa_master=FA,
        models=[],  # violates minItems: 1 in JSON schema
        accounts=[
            schemas.AllocationAccountOut(
                ib_account="BAD",
                client_ref="",
                model_code="",
                capital_usd=100.0,
                account_value_usd=0.0,
                status="new",
                effective_from=TRADE.isoformat(),
                permissions=[],
                mandate_ok=False,
                change="new",
                note="manual override note",
                cash_date=None,
            )
        ],
    )

    service = AllocationReportService(session)
    row = service.approve(invalid_draft, approver)
    assert row.sequence == 1
    assert row.trade_date == TRADE

    doc = json.loads(row.document)
    pub_pem = signing.key_paths("test-key")[1].read_bytes()
    assert signing.verify(doc, pub_pem)
    assert list(doc.keys()) == [
        "schema_version",
        "report_type",
        "report_id",
        "sequence",
        "trade_date",
        "as_of",
        "fa_master",
        "prepared_by",
        "approved_by",
        "models",
        "accounts",
        "integrity",
    ]
    assert "pc" not in doc
    assert "approved_by_name" not in doc
    assert doc["sequence"] == 1
    assert doc["approved_by"] == str(approver.id)
    assert doc["approved_by"] != approver.firebase_uid
    assert doc["as_of"].endswith("+08:00")
    assert doc["models"] == []
    assert doc["accounts"] == [
        {
            "ib_account": "BAD",
            "client_ref": "",
            "model_code": "",
            "capital_usd": 100.0,
            "account_value_usd": 0.0,
            "status": "new",
            "effective_from": "2027-12-07",
            "permissions": [],
            "mandate_ok": False,
            "change": "new",
            "note": "manual override note",
        }
    ]
    assert "cash_date" not in doc["accounts"][0]


def test_approve_missing_signing_key_returns_503(session, world, activity, monkeypatch):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    cached = service.get_draft_out().draft
    assert cached is not None

    monkeypatch.setenv("CRM_SIGNING_KEY_ID", "nonexistent-key")
    _reset()
    with pytest.raises(HTTPException) as exc:
        service.approve(cached, _approver(session))
    assert exc.value.status_code == 503


# ---------------------------------------------------------------------------
# 6. Sequence reuse, multi-snapshot trade dates, HistoryOut, and next-day transitions
# ---------------------------------------------------------------------------


def test_sequence_reused_until_pc_accepts_and_multi_snapshots_ordered_newest_first(
    session, world, activity, monkeypatch
):
    model, u1, u2 = world
    approver = _approver(session)
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)

    # First approval: unchecked -> sequence 1
    d1 = service.get_draft_out().draft
    assert d1 is not None and d1.sequence == 1
    s1 = service.approve(d1, approver)
    s1.created_at = datetime(2027, 12, 7, 9, 0, 0)
    session.add(
        PcAllocationStatus(
            snapshot_id=s1.id,
            checked_at=datetime(2027, 12, 7, 9, 5, 0),
            status="rejected",
            errors=json.dumps(["mandate.missing"]),
            warnings="[]",
        )
    )
    session.commit()

    # Still no accepted snapshot -> draft stays at sequence 1 and accounts stay "new"
    d2 = service.get_draft_out().draft
    assert d2 is not None and d2.sequence == 1
    assert all(a.status == "new" for a in d2.accounts)

    # Second approval on same trade_date: also sequence 1 with distinct report_id
    s2 = service.approve(d2, approver)
    s2.created_at = datetime(2027, 12, 7, 10, 0, 0)
    session.commit()
    assert (s1.sequence, s2.sequence) == (1, 1)
    assert s1.report_id != s2.report_id

    # Both DraftOut.snapshots and HistoryOut.snapshots list [s2, s1] (newest created_at first)
    draft_after_two = service.get_draft_out()
    assert [s.report_id for s in draft_after_two.snapshots] == [s2.report_id, s1.report_id]
    assert draft_after_two.snapshots[0].pc is None
    assert "pc" in draft_after_two.snapshots[0].model_dump()
    assert draft_after_two.snapshots[0].model_dump()["pc"] is None
    assert draft_after_two.snapshots[1].pc is not None
    assert draft_after_two.snapshots[1].pc.status == "rejected"
    assert draft_after_two.snapshots[1].pc.errors == ["mandate.missing"]

    hist = service.get_history(SOURCE)
    hist_dump = hist.model_dump()
    assert set(hist_dump.keys()) == {"sourceDay", "tradeDate", "snapshots"}
    assert (hist.sourceDay, hist.tradeDate) == ("2027-12-06", "2027-12-07")
    assert [s.report_id for s in hist.snapshots] == [s2.report_id, s1.report_id]

    # Once PC marks s2 accepted_with_warnings, sequence advances to 2
    session.add(
        PcAllocationStatus(
            snapshot_id=s2.id,
            checked_at=datetime(2027, 12, 7, 10, 5, 0),
            status="accepted_with_warnings",
            errors="[]",
            warnings=json.dumps(["file.sequence: warning"]),
        )
    )
    session.commit()

    same_day_d3 = service.get_draft_out().draft
    assert same_day_d3 is not None and same_day_d3.sequence == 2
    s3 = service.approve(same_day_d3, approver)
    s3.created_at = datetime(2027, 12, 7, 11, 0, 0)
    session.add(
        PcAllocationStatus(
            snapshot_id=s3.id,
            checked_at=datetime(2027, 12, 7, 11, 5, 0),
            status="accepted",
            errors="[]",
            warnings="[]",
        )
    )
    session.commit()
    assert s3.sequence == 2

    # Next trading day: add redemption on u2, leave u1 without events -> u1 becomes "active", u2 becomes "redeeming"
    session.add(
        ClientAllotmentRedemption(
            user_id=u2.id,
            model_id=model.id,
            multiplier=Decimal("1"),
            kind=AllotRdmpKind.REDEMPTION,
            status=AllotRdmpStatus.APPROVED,
            reference="RD-1",
            agg_before=Decimal("1"),
            agg_after=Decimal("0"),
            expected_cash_out=datetime(2027, 12, 20, 9, 0),
        )
    )
    session.commit()

    nxt = date(2027, 12, 8)
    activity[TRADE] = _facts(TRADE, "U1000001", "U1000002", "U1000003")
    monkeypatch.setattr(svc, "_today_hkt", lambda: nxt)

    next_out = service.get_draft_out()
    assert next_out.draft is not None
    assert next_out.draft.sequence == 3
    by_ib = {a.ib_account: a for a in next_out.draft.accounts}
    assert (by_ib["U1000001"].status, by_ib["U1000001"].change) == ("active", "none")
    assert "cash_date" not in by_ib["U1000001"].model_dump()
    assert (by_ib["U1000003"].status, by_ib["U1000003"].change, by_ib["U1000003"].cash_date) == (
        "redeeming",
        "redemption",
        "2027-12-20",
    )
    assert by_ib["U1000003"].model_dump()["cash_date"] == "2027-12-20"

    # Also check pending allotment transitions to "adding"
    session.add(
        ClientAllotmentRedemption(
            user_id=u1.id,
            model_id=model.id,
            multiplier=Decimal("1"),
            kind=AllotRdmpKind.ALLOTMENT,
            status=AllotRdmpStatus.PENDING,
            reference="AL-1",
            agg_before=Decimal("3"),
            agg_after=Decimal("4"),
        )
    )
    session.commit()
    adding_draft = service.get_draft_out().draft
    assert adding_draft is not None
    adding_by_ib = {a.ib_account: a for a in adding_draft.accounts}
    assert (adding_by_ib["U1000001"].status, adding_by_ib["U1000001"].change) == ("adding", "subscription")


def test_get_history_holiday_or_empty_trade_date(session):
    service = AllocationReportService(session)
    dec25 = date(2026, 12, 25)  # Christmas (US holiday)
    holiday_hist = service.get_history(dec25)
    assert (holiday_hist.sourceDay, holiday_hist.tradeDate, holiday_hist.snapshots) == (
        "2026-12-25",
        None,
        [],
    )

    unapproved = service.get_history(SOURCE)
    assert (unapproved.sourceDay, unapproved.tradeDate, unapproved.snapshots) == (
        "2027-12-06",
        "2027-12-07",
        [],
    )


# ---------------------------------------------------------------------------
# 7. Stale/future/malformed trade_date & duplicate report_id rejections
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bad_trade_date", "expected_status"),
    [
        ("2027-12-06", 409),  # stale (before _today_hkt = 2027-12-07)
        ("2027-12-08", 409),  # future (after _today_hkt = 2027-12-07)
        ("not-a-date", 422),  # malformed ISO date
    ],
)
def test_approve_rejects_stale_future_or_malformed_trade_date(session, bad_trade_date, expected_status):
    draft_in = schemas.SnapshotViewOut(
        sequence=1,
        trade_date=bad_trade_date,
        fa_master=FA,
        models=[],
        accounts=[],
    )
    with pytest.raises(HTTPException) as exc:
        AllocationReportService(session).approve(draft_in, _approver(session))
    assert exc.value.status_code == expected_status
    assert session.query(CrmAllocationSnapshot).count() == 0


def test_approve_duplicate_report_id_raises_409(session):
    fixed_id = str(uuid.uuid4())
    approver = _approver(session)
    service = AllocationReportService(session)

    draft_in = schemas.SnapshotViewOut(
        report_id=fixed_id,
        sequence=1,
        trade_date=TRADE.isoformat(),
        fa_master=FA,
        models=[],
        accounts=[],
    )
    first = service.approve(draft_in, approver)
    assert first.report_id == fixed_id

    with pytest.raises(HTTPException) as exc:
        service.approve(draft_in, approver)
    assert exc.value.status_code == 409
    assert session.query(CrmAllocationSnapshot).count() == 1


# ---------------------------------------------------------------------------
# 8. Approver UUID/name resolution, snapshotTradeDates, and trade_date history
# ---------------------------------------------------------------------------


def test_draft_snapshot_trade_dates_ordered_desc_and_approver_name_resolved(
    session, world, activity, monkeypatch
):
    earlier = date(2027, 12, 3)  # Friday
    prev_thu = date(2027, 12, 2)
    activity[prev_thu] = _facts(prev_thu, "U1000001", "U1000002", "U1000003")
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")

    approver = _approver(session, uid="pm-uuid-test", name="Jane PM")
    service = AllocationReportService(session)

    monkeypatch.setattr(svc, "_today_hkt", lambda: earlier)
    d_earlier = service.get_draft_out().draft
    assert d_earlier is not None
    service.approve(d_earlier, approver)

    monkeypatch.setattr(svc, "_today_hkt", lambda: TRADE)
    d_today = service.get_draft_out().draft
    assert d_today is not None
    row_today = service.approve(d_today, approver)
    # Two snapshots on TRADE to ensure distinct() deduplicates trade_date
    d_today_2 = service.get_draft_out().draft
    assert d_today_2 is not None
    service.approve(d_today_2, approver)

    out = service.get_draft_out()
    assert out.snapshotTradeDates == ["2027-12-07", "2027-12-03"]
    assert out.sourceDay == "2027-12-06"
    assert out.draftOpenHkt == "17:00"
    assert out.deadlineHkt == "18:00"
    assert len(out.snapshots) == 2
    for snap in out.snapshots:
        assert snap.approved_by == str(approver.id)
        assert snap.approved_by_name == "Jane PM"
    assert json.loads(row_today.document)["approved_by"] == str(approver.id)


def test_history_by_trade_date_resolves_uuid_legacy_uid_email_fallback_and_missing(session):
    uuid_approver = _approver(session, uid="fb-new-pm", name="Alice PM")
    legacy_approver = _approver(session, uid="legacy.firebase.uid", name="Bob Legacy")
    email_only_approver = _approver(session, uid="no-name-uid", name=None)
    # Ensure email_only_approver email is distinctive
    email_only_approver.email = "fallback@example.com"
    session.commit()

    def _insert(seq: int, approved_by: str, created_hour: int) -> CrmAllocationSnapshot:
        doc = {
            "schema_version": "1.0",
            "report_type": "allocation_report",
            "report_id": str(uuid.uuid4()),
            "sequence": seq,
            "trade_date": TRADE.isoformat(),
            "as_of": f"2027-12-07T0{created_hour}:00:00+08:00",
            "fa_master": FA,
            "prepared_by": "crm",
            "approved_by": approved_by,
            "models": [],
            "accounts": [],
        }
        row = CrmAllocationSnapshot(
            trade_date=TRADE,
            sequence=seq,
            report_id=doc["report_id"],
            document=json.dumps(doc),
            created_at=datetime(2027, 12, 7, created_hour, 0, 0),
        )
        session.add(row)
        return row

    s_uuid = _insert(1, str(uuid_approver.id), 1)
    s_legacy = _insert(2, "legacy.firebase.uid", 2)
    s_email = _insert(3, str(email_only_approver.id), 3)
    s_unknown = _insert(4, "unknown-uid", 4)
    session.commit()

    service = AllocationReportService(session)
    assert service.repo.approver_names(set()) == {}
    assert service.repo.approver_names({""}) == {}

    hist = service.get_history_by_trade_date(TRADE)
    assert hist.sourceDay == SOURCE.isoformat()
    assert hist.tradeDate == TRADE.isoformat()
    by_id = {s.report_id: s for s in hist.snapshots}
    assert by_id[s_uuid.report_id].approved_by_name == "Alice PM"
    assert by_id[s_legacy.report_id].approved_by_name == "Bob Legacy"
    assert by_id[s_email.report_id].approved_by_name == "fallback@example.com"
    assert by_id[s_unknown.report_id].approved_by_name is None
    assert "approved_by_name" not in by_id[s_unknown.report_id].model_dump()

    # Backwards-compatible get_history(source_day) also resolves approved_by_name
    hist_compat = service.get_history(SOURCE)
    compat_by_id = {s.report_id: s for s in hist_compat.snapshots}
    assert compat_by_id[s_uuid.report_id].approved_by_name == "Alice PM"
    assert compat_by_id[s_legacy.report_id].approved_by_name == "Bob Legacy"


def test_get_history_by_trade_date_non_trading_day_and_empty(session):
    service = AllocationReportService(session)
    holiday = date(2026, 12, 25)  # Friday Christmas
    holiday_hist = service.get_history_by_trade_date(holiday)
    assert (holiday_hist.sourceDay, holiday_hist.tradeDate, holiday_hist.snapshots) == (
        "2026-12-24",
        "2026-12-25",
        [],
    )

    empty_hist = service.get_history_by_trade_date(TRADE)
    assert (empty_hist.sourceDay, empty_hist.tradeDate, empty_hist.snapshots) == (
        SOURCE.isoformat(),
        TRADE.isoformat(),
        [],
    )


# ---------------------------------------------------------------------------
# 9. Open window and manual-edit approval
# ---------------------------------------------------------------------------


def test_is_in_open_window_boundaries():
    tue = date(2027, 12, 7)  # next trading day is Wed 2027-12-08

    # Before 17:00 HKT -> False
    before_open = datetime(2027, 12, 7, 16, 59, tzinfo=svc._HKT).astimezone(svc._UTC)
    assert svc.is_in_open_window(tue, before_open) is False

    # 17:30 HKT -> True
    after_open = datetime(2027, 12, 7, 17, 30, tzinfo=svc._HKT).astimezone(svc._UTC)
    assert svc.is_in_open_window(tue, after_open) is True

    # Next calendar day 01:00 HKT (12:00 PM EST on 2027-12-07) -> True
    past_midnight_hkt = datetime(2027, 12, 8, 1, 0, tzinfo=svc._HKT).astimezone(svc._UTC)
    assert svc.is_in_open_window(tue, past_midnight_hkt) is True

    # Next trading day 00:00 ET -> False
    close_et = datetime(2027, 12, 8, 0, 0, tzinfo=svc._ET).astimezone(svc._UTC)
    assert svc.is_in_open_window(tue, close_et) is False

    # Non-trading days are never in an open window
    assert svc.is_in_open_window(date(2027, 12, 5), after_open) is False
    assert svc.is_in_open_window(date(2027, 12, 24), after_open) is False


def test_get_draft_out_past_midnight_hkt_open_window_resolution(session, world, activity, monkeypatch):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    activity[TRADE] = _facts(TRADE, "U1000001", "U1000002", "U1000003")

    # At 2027-12-08 01:00 HKT (2027-12-07 12:00 EST), 2027-12-07 is still in its open window
    past_midnight_utc = datetime(2027, 12, 8, 1, 0, tzinfo=svc._HKT).astimezone(svc._UTC)
    monkeypatch.setattr(svc, "_now_utc", lambda: past_midnight_utc)
    monkeypatch.setattr(svc, "_today_hkt", lambda: date(2027, 12, 8))

    out = AllocationReportService(session).get_draft_out(None)
    assert out.draft is not None
    assert out.draft.trade_date == "2027-12-07"
    assert out.sourceDay == "2027-12-06"
    assert out.isOpenWindow is True

    # At 2027-12-08 14:00 HKT (2027-12-08 01:00 EST), 2027-12-07 window closed and 2027-12-08 hasn't opened yet
    closed_utc = datetime(2027, 12, 8, 14, 0, tzinfo=svc._HKT).astimezone(svc._UTC)
    monkeypatch.setattr(svc, "_now_utc", lambda: closed_utc)

    closed_out = AllocationReportService(session).get_draft_out(None)
    assert closed_out.draft is not None
    assert closed_out.draft.trade_date == "2027-12-08"
    assert closed_out.sourceDay == "2027-12-07"
    assert closed_out.isOpenWindow is False


def test_approve_during_open_window_with_manual_edits_and_zero_account_model(
    session, activity, monkeypatch
):
    activity.clear()
    approver = _approver(session, uid="manual.pm")
    past_midnight_utc = datetime(2027, 12, 8, 1, 0, tzinfo=svc._HKT).astimezone(svc._UTC)
    monkeypatch.setattr(svc, "_now_utc", lambda: past_midnight_utc)
    monkeypatch.setattr(svc, "_today_hkt", lambda: date(2027, 12, 8))

    edited_draft = schemas.SnapshotViewOut(
        sequence=1,
        trade_date="2027-12-07",
        fa_master=FA,
        models=[
            schemas.AllocationModelOut(model_code="DIV", capital_total_usd=750_000.0, account_count=1),
            schemas.AllocationModelOut(model_code="EMPTY", capital_total_usd=0.0, account_count=0),
        ],
        accounts=[
            schemas.AllocationAccountOut(
                ib_account="U1000001",
                client_ref="C-1ABCDEF",
                model_code="DIV",
                capital_usd=750_000.0,
                account_value_usd=1_000_000.5,
                status="active",
                effective_from="2027-12-07",
                permissions=["stocks"],
                mandate_ok=True,
                change="none",
                note="PM manual adjustment",
            )
        ],
    )

    service = AllocationReportService(session)
    row = service.approve(edited_draft, approver)
    assert row.trade_date == date(2027, 12, 7)

    doc = json.loads(row.document)
    assert doc["models"] == [
        {"model_code": "DIV", "capital_total_usd": 750_000.0, "account_count": 1},
        {"model_code": "EMPTY", "capital_total_usd": 0.0, "account_count": 0},
    ]
    assert len(doc["accounts"]) == 1
    assert doc["accounts"][0]["capital_usd"] == 750_000.0
    assert doc["accounts"][0]["note"] == "PM manual adjustment"

    # Once next trading day begins in ET (00:00 ET), approving 2027-12-07 is rejected with 409
    closed_utc = datetime(2027, 12, 8, 0, 0, tzinfo=svc._ET).astimezone(svc._UTC)
    monkeypatch.setattr(svc, "_now_utc", lambda: closed_utc)
    with pytest.raises(HTTPException) as exc:
        service.approve(edited_draft, approver)
    assert exc.value.status_code == 409


# ---------------------------------------------------------------------------
# 8. Confirmed matrix book_capital feed, fallback & unassigned books
# ---------------------------------------------------------------------------


def test_draft_uses_latest_confirmed_book_capital_and_falls_back_on_mismatch(session, activity):
    from app.libs.allocation_matrix.service import AllocationService

    model = Model(
        id=uuid.uuid4(),
        name="Multi Book",
        status=ModelStatus.LIVE,
        code="MBK",
        model_size=Decimal("50000"),
        required_books=["dt", "pt", "inb"],
        permissions=["stocks"],
    )
    session.add(model)
    session.flush()
    u1 = _client(session, model, 21, "2", {"dt": "U3000001", "pt": "U3000002", "inb": "U3000003"})
    session.commit()

    matrix_svc = AllocationService(session)
    period = matrix_svc.create_period("2027-12")
    matrix_svc.confirm_period(
        period.id,
        actor="pm-1",
        distributions={f"{u1.id}-{model.id}": {"dt": 50_000, "pt": 30_000, "inb": 20_000}},
    )

    activity[SOURCE] = _facts(SOURCE, "U3000001", "U3000002", "U3000003")
    draft = AllocationReportService(session).get_draft_out().draft
    assert draft is not None
    by_ib = {a.ib_account: a.capital_usd for a in draft.accounts}
    assert by_ib == {"U3000001": 50_000.0, "U3000002": 30_000.0, "U3000003": 20_000.0}

    # If live multiplier changes before a new matrix confirmation, report falls back to even split
    sub = session.query(ClientSubscription).filter_by(user_id=u1.id, model_id=model.id).one()
    sub.multiplier = Decimal("4")  # 200_000 / 3 -> 66_666, 66_667, 66_667
    session.commit()

    draft_fallback = AllocationReportService(session).get_draft_out().draft
    assert draft_fallback is not None
    by_ib_fallback = {a.ib_account: a.capital_usd for a in draft_fallback.accounts}
    assert by_ib_fallback == {"U3000001": 66_666.0, "U3000002": 66_667.0, "U3000003": 66_667.0}


def test_draft_emits_unassigned_required_books_without_collision(session, activity):
    model = Model(
        id=uuid.uuid4(),
        name="Three Book",
        status=ModelStatus.LIVE,
        code="TBK",
        model_size=Decimal("100000"),
        required_books=["dt", "pt", "inb"],
        permissions=["stocks"],
    )
    session.add(model)
    session.flush()
    # Only dt is assigned; pt and inb are both unassigned (no ClientIbAccount row / None)
    u1 = _client(session, model, 31, "1", {"dt": "U4000001"})
    session.add(ClientIbAccount(user_id=u1.id, model_id=model.id, book="pt", ib_account=None))
    session.commit()

    activity[SOURCE] = _facts(SOURCE, "U4000001")
    draft = AllocationReportService(session).get_draft_out().draft
    assert draft is not None
    assert len(draft.accounts) == 3
    assigned = [a for a in draft.accounts if a.ib_account == "U4000001"]
    unassigned = [a for a in draft.accounts if a.ib_account == ""]
    assert len(assigned) == 1
    assert assigned[0].capital_usd == 33_333.0
    assert sorted(a.capital_usd for a in unassigned) == [33_333.0, 33_334.0]
    assert draft.models == [
        schemas.AllocationModelOut(model_code="TBK", capital_total_usd=100_000.0, account_count=3)
    ]
