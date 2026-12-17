"""Allocation matrix columns carry required books; cells carry one account per book.

Units stay a single pooled number. Open and confirmed views both read the
live model row and the current client_ib_accounts rows. The snapshot keeps
its stored ib_account and the cell does not display that string.

Run: .venv/Scripts/python.exe -m pytest -q app/libs/allocation_matrix/test_matrix_books.py
"""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import app.models.pm  # noqa: F401 — registers tables
import app.models.users  # noqa: F401
from app.core.database import Base
from app.libs import client_ib_accounts
from app.libs.allocation_matrix.schemas import AllocationViewOut
from app.libs.allocation_matrix.service import AllocationService
from app.models.pm import (
    AllocationModelSnapshot,
    ClientSubscription,
    Model,
    ModelStatus,
)
from app.models.users import ClientProfile, Portal, User


@pytest.fixture
def db():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


def _only_cell(payload: dict) -> dict:
    assert len(payload["cells"]) == 1
    return next(iter(payload["cells"].values()))


def test_three_book_model_returns_three_accounts_and_one_unit_count(db):
    user = User(id=uuid.uuid4(), firebase_uid=uuid.uuid4().hex, portal=Portal.CLIENT)
    model = Model(
        id=uuid.uuid4(),
        name="Diversified",
        status=ModelStatus.LIVE,
        model_size=Decimal("10"),
        master_ib_account="F1111111",
        required_books=["inb", "pt", "dt"],
    )
    db.add(user)
    db.add(ClientProfile(user_id=user.id, name="Ada"))
    db.add(model)
    db.add(
        ClientSubscription(
            user_id=user.id, model_id=model.id, multiplier=Decimal("4")
        )
    )
    db.commit()
    for book, account in (("inb", "U3333333"), ("pt", "U2222222"), ("dt", "U1111111")):
        client_ib_accounts.ensure(
            db, user_id=user.id, model_id=model.id, book=book, account=account
        )
    db.commit()

    service = AllocationService(db)
    opened = service.derive_open_matrix()
    column = opened["models"][0]
    cell = _only_cell(opened)

    assert column["required_books"] == ["dt", "pt", "inb"]
    assert column["master_ib"] == "F1111111"
    assert column["col_units"] == 4
    assert cell["units"] == 4
    assert cell["fund"] == 40
    assert cell["mismatch"] is False
    assert cell["accounts"] == [
        {"book": "dt", "account": "U1111111", "capital": 13},
        {"book": "pt", "account": "U2222222", "capital": 13},
        {"book": "inb", "account": "U3333333", "capital": 14},
    ]
    assert "client_ib" not in cell
    assert opened["count"] == 1

    parsed = AllocationViewOut.from_dict(
        opened, etag="e", periods=[], open_period_id=None
    )
    assert parsed.models[0].required_books == ["dt", "pt", "inb"]
    assert [item.model_dump() for item in next(iter(parsed.cells.values())).accounts] == cell["accounts"]

    period = service.create_period("Nov 2026")
    service.confirm_period(period.id, actor="uid")
    snap = (
        db.query(AllocationModelSnapshot)
        .filter_by(period_id=period.id, user_id=user.id, model_id=model.id)
        .one()
    )
    assert snap.ib_account == "U1111111"

    client_ib_accounts.reassign(
        db, user_id=user.id, model_id=model.id, book="pt", account="U4444444"
    )
    db.commit()

    confirmed = service.derive_confirmed_matrix(period.id)
    confirmed_column = confirmed["models"][0]
    confirmed_cell = _only_cell(confirmed)
    assert confirmed_column["required_books"] == ["dt", "pt", "inb"]
    assert confirmed_column["master_ib"] == "F1111111"
    assert confirmed_cell["units"] == 4
    assert confirmed_cell["fund"] == 40
    assert confirmed_cell["mismatch"] is False
    assert confirmed_cell["accounts"] == [
        {"book": "dt", "account": "U1111111", "capital": 13},
        {"book": "pt", "account": "U4444444", "capital": 13},
        {"book": "inb", "account": "U3333333", "capital": 14},
    ]
    assert "client_ib" not in confirmed_cell
    db.refresh(snap)
    assert snap.ib_account == "U1111111"


def test_manual_distribution_carryover_mismatch_blocking_and_single_book(db):
    u1 = User(id=uuid.uuid4(), firebase_uid=uuid.uuid4().hex, portal=Portal.CLIENT)
    multi = Model(
        id=uuid.uuid4(),
        name="Diversified",
        status=ModelStatus.LIVE,
        model_size=Decimal("50000"),
        master_ib_account="F1111111",
        required_books=["dt", "pt", "inb"],
    )
    single = Model(
        id=uuid.uuid4(),
        name="Single",
        status=ModelStatus.LIVE,
        model_size=Decimal("50000"),
        master_ib_account="F2222222",
        required_books=["dt"],
    )
    db.add_all([u1, ClientProfile(user_id=u1.id, name="Bob"), multi, single])
    db.flush()
    db.add_all(
        [
            ClientSubscription(user_id=u1.id, model_id=multi.id, multiplier=Decimal("2")),
            ClientSubscription(user_id=u1.id, model_id=single.id, multiplier=Decimal("2")),
        ]
    )
    db.commit()

    service = AllocationService(db)
    p1 = service.create_period("2026-11")
    custom_multi = {"dt": 50_000, "pt": 30_000, "inb": 20_000}

    # Invalid distributions are rejected with 409
    for bad in (
        {"dt": 50_000, "pt": 30_000, "inb": 10_000},  # wrong sum
        {"dt": 100_001, "pt": -1, "inb": 0},          # negative
        {"dt": 50_000, "pt": 50_000},                 # missing book key
        {"dt": True, "pt": 50_000, "inb": 49_999},    # bool rejected
    ):
        with pytest.raises(HTTPException) as exc:
            service.confirm_period(
                p1.id,
                actor="pm",
                distributions={f"{u1.id}-{multi.id}": bad},
            )
        assert exc.value.status_code == 409

    # Valid custom distribution freezes into snapshot and renders on confirmed matrix
    service.confirm_period(
        p1.id,
        actor="pm",
        distributions={f"{u1.id}-{multi.id}": custom_multi},
    )
    c_view = service.derive_confirmed_matrix(p1.id)
    assert c_view["cells"][f"{u1.id}-{multi.id}"]["accounts"] == [
        {"book": "dt", "account": None, "capital": 50_000},
        {"book": "pt", "account": None, "capital": 30_000},
        {"book": "inb", "account": None, "capital": 20_000},
    ]

    # Next open period carries over prior confirmed split when Account Fund is unchanged
    p2 = service.create_period("2026-12")
    o_view = service.derive_open_matrix()
    assert o_view["cells"][f"{u1.id}-{multi.id}"]["mismatch"] is False
    assert o_view["cells"][f"{u1.id}-{multi.id}"]["accounts"] == [
        {"book": "dt", "account": None, "capital": 50_000},
        {"book": "pt", "account": None, "capital": 30_000},
        {"book": "inb", "account": None, "capital": 20_000},
    ]

    # Changing multiplier triggers mismatch on multi-book, auto-adjusts single-book
    sub_multi = db.query(ClientSubscription).filter_by(user_id=u1.id, model_id=multi.id).one()
    sub_single = db.query(ClientSubscription).filter_by(user_id=u1.id, model_id=single.id).one()
    sub_multi.multiplier = Decimal("3")   # 150k != 100k
    sub_single.multiplier = Decimal("3")  # 150k, single book -> no mismatch
    db.commit()

    o_mismatch = service.derive_open_matrix()
    assert o_mismatch["cells"][f"{u1.id}-{multi.id}"]["mismatch"] is True
    assert o_mismatch["cells"][f"{u1.id}-{single.id}"]["mismatch"] is False
    assert o_mismatch["cells"][f"{u1.id}-{single.id}"]["accounts"] == [
        {"book": "dt", "account": None, "capital": 150_000},
    ]

    # Confirming without new distribution is blocked with 409
    with pytest.raises(HTTPException) as exc:
        service.confirm_period(p2.id, actor="pm")
    assert exc.value.status_code == 409

    # Providing updated distribution unblocks confirmation
    service.confirm_period(
        p2.id,
        actor="pm",
        distributions={f"{u1.id}-{multi.id}": {"dt": 70_000, "pt": 50_000, "inb": 30_000}},
    )
    p2_view = service.derive_confirmed_matrix(p2.id)
    assert p2_view["cells"][f"{u1.id}-{multi.id}"]["mismatch"] is False
    assert p2_view["cells"][f"{u1.id}-{multi.id}"]["accounts"][0]["capital"] == 70_000
