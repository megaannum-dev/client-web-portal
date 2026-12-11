"""Allocation report router HTTP boundary tests: /draft, /history, RBAC, and /snapshots removal."""

from __future__ import annotations

from datetime import date, datetime
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.database import Base, get_db
from app.libs.allocation_report.router import _get_service
from app.libs.auth.deps import get_current_admin_user
from app.main import app
from app.models.access import AccessLevel, PageAccess
from app.models.users import AdminRole
from tests.conftest import make_admin_stub


@pytest.fixture
def stub_service():
    service = MagicMock()
    service.get_draft_out.return_value = {
        "tradeDate": "2027-12-07",
        "sourceDay": "2027-12-06",
        "nonTradingDay": None,
        "activityMissing": False,
        "deadlineHkt": "17:00",
        "content": {"fa_master": "F9999999", "models": [], "accounts": []},
        "draftDigest": "a" * 64,
        "errors": [],
        "warnings": [],
        "activityDays": ["2027-12-06"],
        "usHolidays": ["2026-12-25", "2027-12-24"],
        "latestSnapshot": None,
    }
    service.get_history.return_value = {
        "sourceDay": "2027-12-06",
        "tradeDate": "2027-12-07",
        "activityDays": ["2027-12-06"],
        "snapshot": {
            "sequence": 1,
            "reportId": "00000000-0000-0000-0000-000000000001",
            "tradeDate": "2027-12-07",
            "sourceDay": "2027-12-06",
            "createdAt": datetime(2027, 12, 7, 9, 0),
            "approvedBy": "alice.pm",
            "content": {"fa_master": "F9999999", "models": [], "accounts": []},
            "pc": {
                "status": "accepted_with_warnings",
                "errors": [],
                "warnings": ["file.sequence: jumped from 141 to 143"],
                "checkedAt": datetime(2027, 12, 7, 9, 15),
            },
        },
    }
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


def test_draft_route_returns_calendar_metadata_and_latest_snapshot(client, stub_service):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/draft")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["activityDays"] == ["2027-12-06"]
    assert "2026-12-25" in body["usHolidays"]
    assert body["latestSnapshot"] is None
    stub_service.get_draft_out.assert_called_once_with(None)


def test_history_route_parses_source_day_and_returns_snapshot(client, stub_service):
    http, _Session, _user = client
    resp = http.get("/api/pm/allocation-report/history?source_day=2027-12-06")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["sourceDay"] == "2027-12-06"
    assert body["snapshot"]["pc"]["warnings"] == ["file.sequence: jumped from 141 to 143"]
    stub_service.get_history.assert_called_once_with(date(2027, 12, 6))


@pytest.mark.parametrize(
    "query",
    ["", "?source_day=not-a-date"],
)
def test_history_route_missing_or_malformed_source_day_is_422(client, stub_service, query):
    http, _Session, _user = client
    resp = http.get(f"/api/pm/allocation-report/history{query}")
    assert resp.status_code == 422
    stub_service.get_history.assert_not_called()


@pytest.mark.parametrize("role", [AdminRole.RM, AdminRole.COMPLIANCE])
def test_unauthorized_role_gets_403_on_draft_and_history(client, role):
    http, Session, _stub_user = client
    other = make_admin_stub(
        Session, role=role, firebase_uid=f"uid-{role.value}", email=f"{role.value}@example.com"
    )
    app.dependency_overrides[get_current_admin_user] = lambda: other

    assert http.get("/api/pm/allocation-report/draft").status_code == 403
    assert http.get("/api/pm/allocation-report/history?source_day=2027-12-06").status_code == 403
