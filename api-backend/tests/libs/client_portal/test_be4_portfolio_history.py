# Portfolio history GET: one point per calendar month that has an allocation snapshot at
# or before its month end; total/per_model are the client's own accounts only, with
# per_model keyed by model NAME. Months with no snapshot are omitted.
#
# Run: .venv/Scripts/python.exe -m pytest -q tests/libs/client_portal/test_be4_portfolio_history.py

from __future__ import annotations

from datetime import datetime

import pytest
from app.libs.client_portal.router import router as client_portal_router
from app.libs.client_portal.schemas import HistoryPointDTO
from app.libs.client_portal.service import ClientPortalService, _month_before
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.libs.auth.deps import get_current_client_user
from tests.libs.client_portal.conftest import (
    acct,
    make_client,
    make_ib_account,
    make_model,
    make_snapshot,
)


@pytest.mark.parametrize("months", [1, 6, 24])
def test_history_is_empty_with_no_snapshot(session, months):
    client_user = make_client(session, name="Cathy Client")
    assert ClientPortalService(session).portfolio_history(client_user.id, months) == []


def test_history_is_per_month_per_client_keyed_by_model_name(session):
    today = datetime.utcnow().date()
    this_month = today.replace(day=1)
    last_month = _month_before(this_month)
    cathy = make_client(session, name="Cathy Client")
    dave = make_client(session, name="Dave Client")
    alpha = make_model(session, name="Alpha Model", code="ALP")
    zeta = make_model(session, name="Zeta Model", code="ZET")
    make_ib_account(session, cathy, alpha, "IB-C1")
    make_ib_account(session, cathy, zeta, "IB-C2")
    make_ib_account(session, dave, alpha, "IB-D1")
    make_snapshot(
        session,
        last_month,
        [acct("IB-C1", "ALP", 100, 100), acct("IB-C2", "ZET", 50, 50), acct("IB-D1", "ALP", 999, 999)],
    )
    make_snapshot(
        session,
        this_month,
        [acct("IB-C1", "ALP", 100, 150), acct("IB-C2", "ZET", 50, 60), acct("IB-D1", "ALP", 999, 5000)],
    )

    # 3-month window: the month before last_month precedes the first snapshot -> omitted
    points = ClientPortalService(session).portfolio_history(cathy.id, 3)

    assert all(isinstance(p, HistoryPointDTO) for p in points)
    assert [p.month for p in points] == [last_month.strftime("%Y-%m"), this_month.strftime("%Y-%m")]
    assert points[0].total == 150.0  # Dave's account excluded
    assert points[0].per_model == {"Alpha Model": 100.0, "Zeta Model": 50.0}
    assert points[1].total == 210.0
    assert points[1].per_model == {"Alpha Model": 150.0, "Zeta Model": 60.0}


def test_history_carries_the_last_snapshot_into_months_without_a_new_one(session):
    today = datetime.utcnow().date()
    last_month = _month_before(today.replace(day=1))
    cathy = make_client(session, name="Cathy Client")
    model = make_model(session, name="Alpha Model", code="ALP")
    make_ib_account(session, cathy, model, "IB-C1")
    make_snapshot(session, last_month, [acct("IB-C1", "ALP", 100, 120)])

    points = ClientPortalService(session).portfolio_history(cathy.id, 2)

    assert [p.total for p in points] == [120.0, 120.0]


# --- months out of [1, 24] 422s at the route's own bound check ---------------------


@pytest.fixture
def scratch_app() -> FastAPI:
    fastapi_app = FastAPI()
    fastapi_app.include_router(client_portal_router, prefix="/api")
    return fastapi_app


@pytest.fixture
def client(scratch_app, db_factory):
    db = db_factory()
    client_user = make_client(db, name="Cathy Client")
    db.close()

    def _override_get_db():
        session = db_factory()
        try:
            yield session
        finally:
            session.close()

    scratch_app.dependency_overrides[get_db] = _override_get_db
    scratch_app.dependency_overrides[get_current_client_user] = lambda: client_user
    try:
        yield TestClient(scratch_app)
    finally:
        scratch_app.dependency_overrides.clear()


@pytest.mark.parametrize("months", [0, 25])
def test_portfolio_history_out_of_bounds_months_returns_422(client, months):
    resp = client.get(f"/api/client/portfolio/history?months={months}")
    assert resp.status_code == 422


def test_portfolio_history_in_bounds_months_returns_200(client):
    resp = client.get("/api/client/portfolio/history?months=6")
    assert resp.status_code == 200, resp.text
    assert resp.json() == []  # no snapshot seeded -> no points


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-q"]))
