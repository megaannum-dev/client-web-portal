"""Allocation report router HTTP boundary tests: /draft, /history, /approve, RBAC, and /snapshots removal."""

from __future__ import annotations

from datetime import date, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.libs.allocation_report import schemas
from app.libs.allocation_report.router import _get_service
from app.libs.auth.deps import get_current_admin_user
from app.main import app
from app.models.access import AccessLevel, PageAccess
from app.models.users import AdminRole
from tests.conftest import make_admin_stub


def _live_draft_payload() -> dict:
    return {
        "schema_version": "1.0",
        "report_type": "allocation_report",
        "sequence": 1,
        "trade_date": "2027-12-07",
        "fa_master": "F9999999",
        "prepared_by": "crm",
        "models": [
            {
                "model_code": "DIV",
                "capital_total_usd": 500000.0,
                "account_count": 1,
            }
        ],
        "accounts": [
            {
                "ib_account": "U1000001",
                "client_ref": "C-1ABCDEF",
                "model_code": "DIV",
                "capital_usd": 500000.0,
                "account_value_usd": 505000.0,
                "status": "new",
                "effective_from": "2027-12-07",
                "permissions": ["stocks"],
                "mandate_ok": True,
                "change": "new",
            }
        ],
    }


def _stored_snapshot_payload(*, pc: dict | None, approved_by_name: str | None = "Alice PM") -> dict:
    payload = {
        **_live_draft_payload(),
        "report_id": "00000000-0000-0000-0000-000000000001",
        "as_of": "2027-12-07T09:00:00+08:00",
        "approved_by": "00000000-0000-0000-0000-0000000000aa",
        "integrity": {
            "body_sha256": "a" * 64,
            "key_id": "test-key",
            "signature": "c2ln",
        },
        "pc": pc,
    }
    if approved_by_name is not None:
        payload["approved_by_name"] = approved_by_name
    return payload


@pytest.fixture
def stub_service():
    service = MagicMock()
    service.get_draft_out.side_effect = lambda _td=None: schemas.DraftOut(
        draft=schemas.SnapshotViewOut.model_validate(_live_draft_payload()),
        snapshots=[schemas.SnapshotViewOut.model_validate(_stored_snapshot_payload(pc=None))],
        activityMissing=False,
        nonTradingDay=None,
        draftOpenHkt="17:00",
        deadlineHkt="18:00",
        isOpenWindow=True,
        snapshotTradeDates=["2027-12-07"],
        sourceDay="2027-12-06",
        activityDays=["2027-12-06"],
        usHolidays=["2026-12-25", "2027-12-24"],
    )
    history_out = schemas.HistoryOut(
        sourceDay="2027-12-06",
        tradeDate="2027-12-07",
        snapshots=[
            schemas.SnapshotViewOut.model_validate(
                _stored_snapshot_payload(
                    pc={
                        "status": "accepted_with_warnings",
                        "errors": [],
                        "warnings": ["file.sequence: jumped from 141 to 143"],
                        "checkedAt": datetime(2027, 12, 7, 9, 15),
                    }
                )
            )
        ],
    )
    service.get_history.side_effect = lambda _sd: history_out
    service.get_history_by_trade_date.side_effect = lambda _td: history_out
    service.approve.return_value = SimpleNamespace(
        sequence=1,
        report_id="00000000-0000-0000-0000-000000000099",
        trade_date=date(2027, 12, 7),
    )
    return service


@pytest.fixture
def client(stub_service):
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    Session = sessionmaker(bind=engine, expire_on_commit=False)

    def _override_get_db():
        db = Session()
        try:
            yield db
        finally:
            db.close()

    stub_user = make_admin_stub(
        Session, role=AdminRole.PM, firebase_uid="uid-ar-router", email="pm@example.com"
    )
    seed_db = Session()
    seed_db.add(PageAccess(page_id="pm.allocation-report", role=AdminRole.PM, level=AccessLevel.EDIT))
    seed_db.commit()
    seed_db.close()
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_admin_user] = lambda: stub_user
    app.dependency_overrides[_get_service] = lambda: stub_service
    try:
        yield TestClient(app), Session, stub_user
    finally:
        app.dependency_overrides.clear()


def test_snapshots_route_is_removed(client):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/snapshots")
    assert resp.status_code == 404
    assert "/api/pm/allocation-report/snapshots" not in app.openapi()["paths"]


def test_draft_route_returns_unified_draft_and_snapshots_list(client, stub_service):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/draft")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert set(body.keys()) == {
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
    assert body["draftOpenHkt"] == "17:00"
    assert body["deadlineHkt"] == "18:00"
    assert body["isOpenWindow"] is True
    assert body["snapshotTradeDates"] == ["2027-12-07"]
    assert body["sourceDay"] == "2027-12-06"
    assert body["activityDays"] == ["2027-12-06"]
    assert "2026-12-25" in body["usHolidays"]

    # Unsigned live draft omits sign-time fields, pc, and null note/cash_date
    for omitted in ("report_id", "as_of", "approved_by", "approved_by_name", "integrity", "pc"):
        assert omitted not in body["draft"]
    assert "note" not in body["draft"]["accounts"][0]
    assert "cash_date" not in body["draft"]["accounts"][0]

    # Stored snapshot includes sign-time fields and explicit "pc": null when unchecked
    assert len(body["snapshots"]) == 1
    snap = body["snapshots"][0]
    assert snap["report_id"] == "00000000-0000-0000-0000-000000000001"
    assert snap["approved_by_name"] == "Alice PM"
    assert "pc" in snap and snap["pc"] is None
    stub_service.get_draft_out.assert_called_once_with(None)


def test_draft_route_malformed_trade_date_is_422(client, stub_service):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/draft?trade_date=not-a-date")
    assert resp.status_code == 422
    stub_service.get_draft_out.assert_not_called()


def test_history_route_by_trade_date(client, stub_service):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/history?trade_date=2027-12-07")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert set(body.keys()) == {"sourceDay", "tradeDate", "snapshots"}
    assert body["sourceDay"] == "2027-12-06"
    assert body["tradeDate"] == "2027-12-07"
    assert len(body["snapshots"]) == 1
    assert body["snapshots"][0]["approved_by_name"] == "Alice PM"
    assert body["snapshots"][0]["pc"]["warnings"] == ["file.sequence: jumped from 141 to 143"]
    stub_service.get_history_by_trade_date.assert_called_once_with(date(2027, 12, 7))
    stub_service.get_history.assert_not_called()


def test_history_route_returns_snapshots_list_without_activity_days_or_singular_snapshot(client, stub_service):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/history?source_day=2027-12-06")
    assert resp.status_code == 200, resp.text
    body = resp.json()

    assert set(body.keys()) == {"sourceDay", "tradeDate", "snapshots"}
    assert "activityDays" not in body
    assert "snapshot" not in body
    assert body["sourceDay"] == "2027-12-06"
    assert body["tradeDate"] == "2027-12-07"
    assert len(body["snapshots"]) == 1
    assert body["snapshots"][0]["pc"]["warnings"] == ["file.sequence: jumped from 141 to 143"]
    stub_service.get_history.assert_called_once_with(date(2027, 12, 6))
    stub_service.get_history_by_trade_date.assert_not_called()


@pytest.mark.parametrize("query", ["", "?source_day=not-a-date", "?trade_date=not-a-date"])
def test_history_route_missing_or_malformed_query_is_422(client, stub_service, query):
    http, _Session, _user = client
    resp = http.get(f"/api/pm/allocation-report/history{query}")
    assert resp.status_code == 422
    stub_service.get_history.assert_not_called()
    stub_service.get_history_by_trade_date.assert_not_called()


def test_approve_route_accepts_draft_without_digest_even_when_schema_invalid(client, stub_service):
    http, _Session, stub_user = client
    payload = {
        "draft": {
            "schema_version": "1.0",
            "report_type": "allocation_report",
            "sequence": 1,
            "trade_date": "2027-12-07",
            "fa_master": "F9999999",
            "prepared_by": "crm",
            "models": [],
            "accounts": [],
        }
    }
    resp = http.post("/api/pm/allocation-report/approve", json=payload)
    assert resp.status_code == 200, resp.text
    assert resp.json() == {
        "sequence": 1,
        "reportId": "00000000-0000-0000-0000-000000000099",
        "tradeDate": "2027-12-07",
    }
    stub_service.approve.assert_called_once()
    called_draft, called_user = stub_service.approve.call_args.args
    assert isinstance(called_draft, schemas.SnapshotViewOut)
    assert called_draft.trade_date == "2027-12-07"
    assert called_draft.models == []
    assert called_user == stub_user


@pytest.mark.parametrize(
    "bad_body",
    [
        {},
        {"tradeDate": "2027-12-07", "draftDigest": "a" * 64},
        {"draft": {"trade_date": "2027-12-07"}},  # missing required SnapshotViewOut fields
    ],
)
def test_approve_route_malformed_body_is_422(client, stub_service, bad_body):
    http, _Session, _user = client
    resp = http.post("/api/pm/allocation-report/approve", json=bad_body)
    assert resp.status_code == 422
    stub_service.approve.assert_not_called()


def test_approve_route_passes_manually_edited_models_including_zero_account_model(client, stub_service):
    http, _Session, stub_user = client
    payload = {
        "draft": {
            **_live_draft_payload(),
            "models": [
                {"model_code": "DIV", "capital_total_usd": 750000.0, "account_count": 1},
                {"model_code": "NEWM", "capital_total_usd": 0.0, "account_count": 0},
            ],
            "accounts": [
                {
                    **_live_draft_payload()["accounts"][0],
                    "capital_usd": 750000.0,
                    "note": "manual edit",
                }
            ],
        }
    }
    resp = http.post("/api/pm/allocation-report/approve", json=payload)
    assert resp.status_code == 200, resp.text
    called_draft, called_user = stub_service.approve.call_args.args
    assert [(m.model_code, m.account_count) for m in called_draft.models] == [("DIV", 1), ("NEWM", 0)]
    assert called_draft.accounts[0].capital_usd == 750000.0
    assert called_draft.accounts[0].note == "manual edit"
    assert called_user == stub_user


@pytest.mark.parametrize("role", [AdminRole.RM, AdminRole.COMPLIANCE])
def test_unauthorized_role_gets_403_on_draft_history_and_approve(client, role):
    http, Session, _stub_user = client
    other = make_admin_stub(
        Session, role=role, firebase_uid=f"uid-{role.value}", email=f"{role.value}@example.com"
    )
    app.dependency_overrides[get_current_admin_user] = lambda: other

    assert http.get("/api/pm/allocation-report/draft").status_code == 403
    assert http.get("/api/pm/allocation-report/history?source_day=2027-12-06").status_code == 403
    assert http.post("/api/pm/allocation-report/approve", json={"draft": _live_draft_payload()}).status_code == 403
