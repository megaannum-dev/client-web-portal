"""AllocationReportService on sqlite create_all: draft rows, activity missing, approve + sign."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core import signing
from app.core.config import get_settings
from app.core.database import Base
from app.core.flex_activity import ActivityAccount, ActivityFacts
from app.core.flex_query import FlexUnavailable
from app.libs.allocation_report import service as svc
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
from app.models.users import ClientProfile, Portal, User

TRADE = date(2027, 12, 7)  # Tuesday; far enough ahead that "trade date before today" never fires
SOURCE = date(2027, 12, 6)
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


def _client(db, model, n: int, multiplier: str, books: dict[str, str]) -> User:
    user = User(id=uuid.uuid4(), firebase_uid=f"uid-{n}", email=f"c{n}@example.com", portal=Portal.CLIENT)
    db.add(user)
    db.flush()
    db.add(ClientProfile(user_id=user.id, client_ref=f"C-{n}ABCDEF", name=f"Client {n}"))
    db.add(ClientSubscription(user_id=user.id, model_id=model.id, multiplier=Decimal(multiplier)))
    for book, ib in books.items():
        db.add(ClientIbAccount(user_id=user.id, model_id=model.id, book=book, ib_account=ib))
    db.add(
        ClientOnboarding(
            user_id=user.id, model_id=model.id, multiplier=Decimal(multiplier),
            status=OnboardingStatus.ACTIVE, id_type="Passport", id_number=f"P{n}",
        )
    )
    db.flush()
    return user


@pytest.fixture
def world(session):
    """DIV (size 500k). Client 1: 3 units, books pt + dt (-> 1.0m on dt, 0.5m on pt). Client 2: 1 unit."""
    model = Model(
        id=uuid.uuid4(), name="Dividend", status=ModelStatus.LIVE, code="DIV",
        model_size=Decimal("500000"), permissions=["stocks", "options"],
    )
    session.add(model)
    session.flush()
    u1 = _client(session, model, 1, "3", {"pt": "U1000002", "dt": "U1000001"})
    u2 = _client(session, model, 2, "1", {"dt": "U1000003"})
    session.commit()
    return model, u1, u2


def _approver(session) -> User:
    user = User(id=uuid.uuid4(), firebase_uid="alice.pm", email="alice@example.com", portal=Portal.ADMIN)
    session.add(user)
    session.commit()
    return user


def _accounts(draft) -> dict:
    return {a["ib_account"]: a for a in draft.content["accounts"]}


def test_draft_rows_split_and_first_report_is_all_new(session, world, activity):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    draft = AllocationReportService(session).build_draft(TRADE)
    assert not draft.activity_missing and draft.source_day == SOURCE
    assert draft.errors == []
    rows = _accounts(draft)
    assert set(rows) == {"U1000001", "U1000002", "U1000003"}
    assert rows["U1000001"]["capital_usd"] == 1_000_000  # first book (dt) takes the remainder
    assert rows["U1000002"]["capital_usd"] == 500_000
    assert rows["U1000003"]["capital_usd"] == 500_000
    r = rows["U1000001"]
    assert (r["client_ref"], r["model_code"], r["account_value_usd"]) == ("C-1ABCDEF", "DIV", 1000000.5)
    assert (r["status"], r["change"], r["effective_from"], r["mandate_ok"]) == ("new", "new", "2027-12-07", True)
    assert r["permissions"] == ["stocks", "options"]
    assert draft.content["models"] == [{"model_code": "DIV", "capital_total_usd": 2_000_000, "account_count": 3}]
    assert draft.digest and "report_id" not in draft.content and "integrity" not in draft.content


def test_statuses_after_a_first_report(session, world, activity):
    _, u1, u2 = world
    approver = _approver(session)
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    first = AllocationReportService(session).build_draft(TRADE)
    AllocationReportService(session).approve(TRADE, first.digest, approver)

    model = world[0]
    session.add_all([
        ClientAllotmentRedemption(
            user_id=u1.id, model_id=model.id, multiplier=Decimal("1"), kind=AllotRdmpKind.ALLOTMENT,
            status=AllotRdmpStatus.PENDING, reference="AL-1", agg_before=Decimal("3"), agg_after=Decimal("4"),
        ),
        ClientAllotmentRedemption(
            user_id=u2.id, model_id=model.id, multiplier=Decimal("1"), kind=AllotRdmpKind.REDEMPTION,
            status=AllotRdmpStatus.APPROVED, reference="RD-1", agg_before=Decimal("1"), agg_after=Decimal("0"),
            expected_cash_out=datetime(2027, 12, 20, 9, 0),
        ),
    ])
    session.commit()
    nxt = date(2027, 12, 8)
    activity[TRADE] = _facts(TRADE, "U1000001", "U1000002", "U1000003")
    rows = _accounts(AllocationReportService(session).build_draft(nxt))
    assert (rows["U1000001"]["status"], rows["U1000001"]["change"]) == ("adding", "subscription")
    assert (rows["U1000003"]["status"], rows["U1000003"]["change"]) == ("redeeming", "redemption")
    assert rows["U1000003"]["cash_date"] == "2027-12-20"
    assert rows["U1000002"]["status"] == "adding"  # same subscription as U1000001
    assert "cash_date" not in rows["U1000001"]


def test_state_without_events_is_active_unless_unreported():
    state = AllocationReportService._state
    assert state([], "U1", TRADE, {"U1"}) == ("active", "none", None)
    assert state([], "U1", TRADE, set()) == ("new", "new", None)


def test_activity_missing(session, world, activity):
    draft = AllocationReportService(session).build_draft(TRADE)
    assert draft.activity_missing and draft.source_day == SOURCE and draft.content is None
    # nothing archived at all
    assert AllocationReportService(session).build_draft(None).activity_missing


def test_default_draft_uses_today_hkt_and_previous_trading_day_after_holiday(session, world, activity, monkeypatch):
    # 2026-01-19 is Monday MLK Day (US holiday); 2026-01-20 is Tuesday, whose previous trading day is Friday 2026-01-16
    fri = date(2026, 1, 16)
    tue = date(2026, 1, 20)
    activity[fri] = _facts(fri, "U1000001", "U1000002", "U1000003")
    monkeypatch.setattr(svc, "_today_hkt", lambda: tue)
    draft = AllocationReportService(session).build_draft(None)
    assert (draft.source_day, draft.trade_date, draft.non_trading_day) == (fri, tue, None)
    assert not draft.activity_missing and draft.content is not None


def test_us_holiday_opens_no_draft_and_blocks_approve(session, world, activity, monkeypatch):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    digest = service.build_draft(TRADE).digest
    # 2027-12-24 is a US holiday in us_holiday.json
    holiday = date(2027, 12, 24)
    monkeypatch.setattr(svc, "_today_hkt", lambda: holiday)
    draft = service.build_draft(None)
    assert draft.non_trading_day == holiday
    assert draft.trade_date is None and draft.source_day is None
    assert not draft.activity_missing and draft.content is None and draft.digest is None
    with pytest.raises(HTTPException) as exc:
        service.approve(TRADE, digest, _approver(session))
    assert exc.value.status_code == 409
    assert session.query(CrmAllocationSnapshot).count() == 0


def test_account_missing_from_statement_is_an_error(session, world, activity):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002")
    draft = AllocationReportService(session).build_draft(TRADE)
    assert "account.not_in_ib" in {e.code for e in draft.errors}


def test_approve_digest_mismatch_is_409(session, world, activity):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    with pytest.raises(HTTPException) as exc:
        AllocationReportService(session).approve(TRADE, "0" * 64, _approver(session))
    assert exc.value.status_code == 409
    assert session.query(CrmAllocationSnapshot).count() == 0


def test_approve_signs_and_sequence_increments(session, world, activity):
    approver = _approver(session)
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    activity[TRADE] = _facts(TRADE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    one = service.approve(TRADE, service.build_draft(TRADE).digest, approver)
    two_day = date(2027, 12, 8)
    two = service.approve(two_day, service.build_draft(two_day).digest, approver)
    assert (one.sequence, two.sequence) == (1, 2)
    doc = json.loads(two.document)
    assert signing.verify(doc, signing.key_paths("test-key")[1].read_bytes())
    assert (doc["prepared_by"], doc["approved_by"], doc["fa_master"]) == ("crm", "alice.pm", FA)
    assert doc["as_of"].endswith("+08:00") and doc["report_id"] == two.report_id != one.report_id


def test_draft_with_errors_is_never_inserted(session, world, activity):
    _, _, u2 = world
    session.query(ClientOnboarding).filter(ClientOnboarding.user_id == u2.id).update(
        {"status": OnboardingStatus.PENDING_REVIEW}
    )
    session.commit()
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    draft = service.build_draft(TRADE)
    assert "mandate.missing" in {e.code for e in draft.errors}
    with pytest.raises(HTTPException) as exc:
        service.approve(TRADE, draft.digest, _approver(session))
    assert exc.value.status_code == 422
    assert session.query(CrmAllocationSnapshot).count() == 0


def test_bad_staff_id_is_422(session, world, activity):
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    approver = _approver(session)
    approver.firebase_uid = "x"  # fails ^[A-Za-z0-9._-]{2,40}$
    service = AllocationReportService(session)
    with pytest.raises(HTTPException) as exc:
        service.approve(TRADE, service.build_draft(TRADE).digest, approver)
    assert exc.value.status_code == 422


def test_snapshots_list_removed_from_service_and_repo():
    from app.libs.allocation_report.repository import AllocationReportRepository

    assert not hasattr(AllocationReportService, "list_snapshots")
    assert not hasattr(AllocationReportRepository, "snapshots_with_status")


def test_get_draft_out_includes_activity_days_holidays_and_latest_snapshot(session, world, activity):
    prev_day = date(2027, 12, 3)  # Friday before SOURCE (Monday 2027-12-06)
    activity[prev_day] = _facts(prev_day, "U1000001", "U1000002", "U1000003")
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)

    before = service.get_draft_out()
    assert before.activityDays == ["2027-12-06", "2027-12-03"]
    assert "2026-12-25" in before.usHolidays and "2027-12-24" in before.usHolidays
    assert before.latestSnapshot is None

    row = service.approve(TRADE, before.draftDigest, _approver(session))
    after = service.get_draft_out()
    assert after.latestSnapshot is not None
    assert (after.latestSnapshot.sequence, after.latestSnapshot.reportId, after.latestSnapshot.pc) == (
        1, row.report_id, None,
    )
    assert after.latestSnapshot.sourceDay == "2027-12-06"


def test_get_history_resolves_source_day_and_joins_pc_status(session, world, activity):
    approver = _approver(session)
    activity[SOURCE] = _facts(SOURCE, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)

    row = service.approve(TRADE, service.build_draft(TRADE).digest, approver)
    session.add(PcAllocationStatus(
        snapshot_id=row.id,
        checked_at=datetime(2027, 12, 7, 9, 30),
        status="accepted_with_warnings",
        errors="[]",
        warnings=json.dumps([
            "accounts[1]: value at IB 400,000 is below 90% of its capital 500,000; a person decides before sizes change",
            "file.sequence: jumped from 141 to 143",
        ]),
    ))
    session.commit()

    hist = service.get_history(SOURCE)
    assert (hist.sourceDay, hist.tradeDate) == ("2027-12-06", "2027-12-07")
    assert hist.snapshot is not None
    assert (hist.snapshot.sequence, hist.snapshot.approvedBy) == (1, "alice.pm")
    assert len(hist.snapshot.content["accounts"]) == 3
    assert hist.snapshot.pc is not None
    assert hist.snapshot.pc.status == "accepted_with_warnings"
    assert hist.snapshot.pc.warnings == [
        "accounts[1]: value at IB 400,000 is below 90% of its capital 500,000; a person decides before sizes change",
        "file.sequence: jumped from 141 to 143",
    ]


def test_get_history_unapproved_or_holiday_source_day_returns_none_snapshot(session, world, activity):
    approver = _approver(session)
    dec24 = date(2026, 12, 24)
    dec25 = date(2026, 12, 25)  # Christmas (US holiday)
    dec28 = date(2026, 12, 28)  # next trading day after dec24
    activity[dec24] = _facts(dec24, "U1000001", "U1000002", "U1000003")
    service = AllocationReportService(session)
    doc = {
        **service.build_draft(dec28).content,
        "trade_date": dec28.isoformat(),
        "report_id": str(uuid.uuid4()),
        "sequence": 1,
        "as_of": "2026-12-28T09:00:00+08:00",
        "prepared_by": "crm",
        "approved_by": approver.firebase_uid,
    }
    service.repo.insert_snapshot(dec28, 1, doc["report_id"], json.dumps(doc))
    session.commit()

    assert service.get_history(dec24).snapshot is not None
    holiday_hist = service.get_history(dec25)
    assert (holiday_hist.tradeDate, holiday_hist.snapshot) == (None, None)
    unapproved = service.get_history(SOURCE)
    assert (unapproved.tradeDate, unapproved.snapshot) == ("2027-12-07", None)
