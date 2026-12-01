"""BE-6: GET path serves traded amounts from the stored documents."""

from __future__ import annotations

import json
from datetime import date
from decimal import Decimal

import pytest

from app.libs.post_trade_allocation.service import PostTradeAllocationService
from app.models.pm import ClientIbAccount, ClientSubscription
from app.models.users import ClientProfile
from tests.libs.post_trade_allocation.conftest import make_model, make_user

D1, D2, D3 = date(2026, 6, 1), date(2026, 6, 2), date(2026, 6, 3)


def fill(account, side="BUY", qty=10, price=100, mult=1, line_type="execution", commission=-1):
    return {
        "line_type": line_type,
        "ib_account": account,
        "side": side,
        "quantity": qty,
        "price": price,
        "ib_commission": commission,
        "instrument": {"multiplier": mult, "currency": "USD"},
    }


def put(db, day, fills, version=1):
    doc = {"trade_date": day.isoformat(), "version": version, "fill_count": len(fills), "fills": fills}
    PostTradeAllocationService(db).repo.insert_document(day, version, json.dumps(doc))


def own(db, user, model, account, book="dt", units=None):
    db.add(ClientIbAccount(user_id=user.id, model_id=model.id, book=book, ib_account=account))
    if units is not None and not db.get(ClientSubscription, (user.id, model.id)):
        db.add(ClientSubscription(user_id=user.id, model_id=model.id, multiplier=Decimal(str(units))))
    db.flush()


def name(db, user, text):
    db.add(ClientProfile(user_id=user.id, name=text))
    db.flush()


@pytest.fixture
def service(session):
    return PostTradeAllocationService(session)


@pytest.fixture
def world(session):
    """Model Zero (master UM1) with clients Alice (two books) and Bob."""
    zero = make_model(session, name="Zero")
    zero.master_ib_account = "UM1"
    alice, bob = make_user(session, email="alice@x.com"), make_user(session, email="bob@x.com")
    name(session, alice, "Alice")
    own(session, alice, zero, "UA1", "dt", units=3)
    own(session, alice, zero, "UA2", "pt")
    own(session, bob, zero, "UB1", "dt", units=1)
    return zero, alice, bob


def test_sign_commission_and_line_types(session, service, world):
    put(session, D1, [
        fill("UA1", "BUY", 10, 100),                        # -1000
        fill("UA1", "SELL", 5, 50, mult=2, commission=-9),  # +500
        fill("UA1", "SELL", 99, 99, line_type="expiration"),
        fill("UA1", "SELL", 99, 99, line_type="assignment"),
    ])
    assert service.get_view("2026-06-01").grandTotal == -500.0


def test_skips_fill_with_missing_field(session, service, world):
    put(session, D1, [fill("UA1", price=None), fill("UA1", "SELL", 1, 10)])
    assert service.get_view("20260601").grandTotal == 10.0


def test_client_with_two_accounts_sums(session, service, world):
    zero, alice, _ = world
    put(session, D1, [fill("UA1", "SELL", 1, 100), fill("UA2", "SELL", 1, 50)])
    view = service.get_view("2026-06-01")
    (model,) = view.models
    assert model.id == str(zero.id) and model.name == "Zero" and model.acct == "UM1"
    (share,) = model.clientShares
    assert share.clientId == str(alice.id) and share.name == "Alice"
    assert share.allocated == 150.0 and share.units == 3.0 and share.pct == 100


def test_two_clients_pct_and_sort(session, service, world):
    put(session, D1, [fill("UA1", "SELL", 3, 100), fill("UB1", "SELL", 1, 100)])
    model = service.get_view("2026-06-01").models[0]
    assert model.traded == 400.0 and model.unitsTotal == 4.0
    assert [(c.name, c.allocated, c.pct) for c in model.clientShares] == [
        ("Alice", 300.0, 75),
        ("bob@x.com", 100.0, 25),  # no profile name -> email
    ]


def test_unassigned_bucket_and_grand_total(session, service, world):
    put(session, D1, [fill("UA1", "SELL", 1, 100), fill("UZ9", "BUY", 1, 30)])
    view = service.get_view("2026-06-01")
    assert [m.name for m in view.models] == ["Unassigned", "Zero"]
    un = view.models[0]
    assert (un.id, un.acct, un.traded, un.unitsTotal, un.clientShares) == ("unassigned", "", -30.0, 0, [])
    assert view.grandTotal == 70.0 and view.tradeDate == "2026-06-01"


def test_latest_version_wins_and_v1_untouched(session, service, world):
    put(session, D1, [fill("UA1", "SELL", 1, 100)], version=1)
    put(session, D1, [fill("UA1", "SELL", 1, 200)], version=2)
    assert service.get_view("2026-06-01").grandTotal == 200.0
    v1 = [r for r in service.repo.latest_documents(D1, D1)]
    assert len(v1) == 1
    from app.models.post_trade_allocation import CrmPostTradeAllocation

    old = session.query(CrmPostTradeAllocation).filter_by(version=1).one()
    assert json.loads(old.document)["fills"][0]["price"] == 100


def test_get_view_none_uses_newest_and_no_documents(session, service, world):
    assert service.get_view(None) is None
    assert service.get_view("garbage") is None
    put(session, D1, [fill("UA1", "SELL", 1, 10)])
    put(session, D2, [fill("UA1", "SELL", 1, 20)])
    assert service.get_view(None).tradeDate == "2026-06-02"
    assert service.get_view("2026-06-09") is None


def test_list_runs_order_and_include_empty(session, service, world):
    put(session, D1, [fill("UA1", "SELL", 1, 10)])
    put(session, D2, [])
    put(session, D3, [fill("UA1", "BUY", 1, 5)])
    assert [(r.date, r.grandTotal) for r in service.list_runs().runs] == [
        ("2026-06-03", -5.0),
        ("2026-06-01", 10.0),
    ]
    assert [r.date for r in service.list_runs(include_empty=True).runs] == [
        "2026-06-03",
        "2026-06-02",
        "2026-06-01",
    ]


def test_history_all_models_vs_model_id(session, service, world):
    zero, *_ = world
    put(session, D1, [fill("UA1", "SELL", 1, 100), fill("UZ9", "SELL", 1, 7)])
    put(session, D2, [fill("UZ9", "SELL", 1, 3)])
    put(session, D3, [fill("UA1", "SELL", 1, 1)])
    series = service.get_history(D1, D2).series
    assert [(p.date, p.pnl) for p in series] == [("2026-06-01", 107.0), ("2026-06-02", 3.0)]
    mine = service.get_history(D1, D3, str(zero.id)).series
    assert [p.pnl for p in mine] == [100.0, 0.0, 1.0]
    assert [p.pnl for p in service.get_history(D1, D2, "unassigned").series] == [7.0, 3.0]
