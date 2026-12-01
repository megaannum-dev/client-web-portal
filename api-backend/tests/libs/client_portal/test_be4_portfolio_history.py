# Portfolio history GET: points are a deterministic MOCK ramp
# (app.libs.mock_money.mock_history_total) over the real month window;
# per_model is always {}; the route's months bounds are unchanged.
#
# Run: .venv/Scripts/python.exe -m pytest -q tests/libs/client_portal/test_be4_portfolio_history.py

from __future__ import annotations

import pytest
from app.libs.client_portal.router import router as client_portal_router
from app.libs.client_portal.schemas import HistoryPointDTO
from app.libs.client_portal.service import ClientPortalService
from app.libs.mock_money import MOCK_AMOUNT_IN_TRADE, mock_history_total
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.libs.auth.deps import get_current_client_user
from tests.libs.client_portal.conftest import make_client


@pytest.mark.parametrize("months", [1, 6, 24])
def test_history_returns_exactly_months_points(session, months):
    client_user = make_client(session, name="Cathy Client")
    points = ClientPortalService(session).portfolio_history(client_user.id, months)
    assert len(points) == months
    assert all(isinstance(p, HistoryPointDTO) for p in points)


def test_history_is_a_deterministic_ramp_with_empty_per_model(session):
    client_user = make_client(session, name="Cathy Client")
    svc = ClientPortalService(session)
    points = svc.portfolio_history(client_user.id, 6)

    assert [p.total for p in points] == [float(mock_history_total(i, 6)) for i in range(6)]
    assert points[0].total == 0.0
    assert points[-1].total == float(MOCK_AMOUNT_IN_TRADE)
    assert all(p.per_model == {} for p in points)
    assert points == svc.portfolio_history(client_user.id, 6)  # repeatable
    months = [p.month for p in points]
    assert months == sorted(months)  # oldest first


def test_single_point_window_does_not_divide_by_zero(session):
    client_user = make_client(session, name="Cathy Client")
    (point,) = ClientPortalService(session).portfolio_history(client_user.id, 1)
    assert point.total == float(MOCK_AMOUNT_IN_TRADE)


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
    assert len(resp.json()) == 6


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-q"]))
