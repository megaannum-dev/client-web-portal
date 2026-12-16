"""Default GET /api/pm/allocation behavior when no open period exists.

Without ?period, the route must serve the latest confirmed period from
allocation_model_snapshots when no open period exists, rather than falling
through to live client_subscriptions.
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.models.pm  # noqa: F401
import app.models.users  # noqa: F401
from app.core.database import Base
from app.libs.allocation_matrix import cache as alloc_cache
from app.libs.allocation_matrix.router import get_allocation
from app.libs.allocation_matrix.service import AllocationService
from app.models.pm import ClientSubscription, Model, ModelStatus
from app.models.users import ClientProfile, Portal, User


@pytest.fixture
def db():
    alloc_cache._cache.clear()
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield session
    finally:
        session.close()
        alloc_cache._cache.clear()


def _seed_subscription(db, units: str = "4"):
    user = User(id=uuid.uuid4(), firebase_uid=uuid.uuid4().hex, portal=Portal.CLIENT)
    model = Model(
        id=uuid.uuid4(),
        name="Alpha",
        status=ModelStatus.LIVE,
        model_size=Decimal("100000"),
        master_ib_account="F1111111",
        required_books=["dt"],
    )
    sub = ClientSubscription(
        user_id=user.id,
        model_id=model.id,
        multiplier=Decimal(units),
    )
    db.add_all([user, ClientProfile(user_id=user.id, name="Alice"), model, sub])
    db.commit()
    return user, model, sub


def test_default_route_reads_confirmed_snapshot_when_no_open_period(db):
    user, model, sub = _seed_subscription(db, units="4")
    svc = AllocationService(db)
    period = svc.create_period("2026-11")
    svc.confirm_period(period.id, actor="pm-uid")

    # Mutate live subscription (allotment / redemption) after confirmation.
    sub.multiplier = Decimal("10")
    db.commit()

    resp = Response()
    view = get_allocation(response=resp, service=svc, _=user, period=None)

    key = f"{user.id}-{model.id}"
    assert view.is_open is False
    assert view.period_id == str(period.id)
    assert view.open_period_id is None
    assert view.cells[key].units == 4.0
    assert view.cells[key].fund == 400000.0
    assert resp.headers["ETag"] == str(period.id)


def test_default_route_reads_live_subscriptions_when_open_period_exists(db):
    user, model, sub = _seed_subscription(db, units="4")
    svc = AllocationService(db)
    p1 = svc.create_period("2026-11")
    svc.confirm_period(p1.id, actor="pm-uid")
    p2 = svc.create_period("2026-12")

    sub.multiplier = Decimal("7")
    db.commit()

    resp = Response()
    view = get_allocation(response=resp, service=svc, _=user, period=None)

    assert view.is_open is True
    assert view.open_period_id == str(p2.id)
    assert len(view.cells) == 1
    cell = next(iter(view.cells.values()))
    assert cell.units == 7.0
    assert cell.fund == 700000.0


def test_default_route_reads_live_subscriptions_when_no_periods_exist(db):
    user, model, _ = _seed_subscription(db, units="3")
    svc = AllocationService(db)

    resp = Response()
    view = get_allocation(response=resp, service=svc, _=user, period=None)

    assert view.is_open is True
    assert view.periods == []
    assert len(view.cells) == 1
    assert next(iter(view.cells.values())).units == 3.0
