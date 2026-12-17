"""Unit tests for allocation_report utils, repository snapshot queries, and snapshot DB constraints."""

from __future__ import annotations

import json
import uuid
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.libs.allocation_report as allocation_report_pkg
from app.core.database import Base
from app.libs.allocation_report.repository import ACCEPTED_PC_STATUSES, AllocationReportRepository
from app.libs.allocation_report.utils import (
    client_accounts,
    latest_doc,
    split_capital,
    sums,
)
from app.models.allocation_report import CrmAllocationSnapshot, PcAllocationStatus
from app.models.pm import ClientIbAccount, Model, ModelStatus
from app.models.users import Portal, User

MIN = Decimal("500000")


@pytest.fixture
def session():
    eng = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(eng)
    db = sessionmaker(bind=eng, autoflush=False, autocommit=False)()
    try:
        yield db
    finally:
        db.close()


# ---------------------------------------------------------------------------
# 1. split_capital (even split, remainder on last account(s))
# ---------------------------------------------------------------------------


def test_split_capital_single_account_gets_everything():
    assert split_capital(Decimal("750000"), ["U1"]) == {"U1": Decimal("750000")}


def test_split_capital_even_with_remainder_on_last():
    out = split_capital(Decimal("100000"), ["U1", "U2", "U3"])
    assert out == {
        "U1": Decimal("33333"),
        "U2": Decimal("33333"),
        "U3": Decimal("33334"),
    }
    assert sum(out.values()) == Decimal("100000")


def test_split_capital_remainder_two_on_last_two():
    out = split_capital(Decimal("2000000"), ["U1", "U2", "U3"])
    assert out == {
        "U1": Decimal("666666"),
        "U2": Decimal("666667"),
        "U3": Decimal("666667"),
    }
    assert sum(out.values()) == Decimal("2000000")


def test_split_capital_empty_accounts():
    assert split_capital(Decimal("100000"), []) == {}


# ---------------------------------------------------------------------------
# 2. Obsolete module files removed
# ---------------------------------------------------------------------------


def test_capital_and_client_money_modules_removed():
    pkg_dir = Path(allocation_report_pkg.__file__).resolve().parent
    assert not (pkg_dir / "capital.py").exists()
    assert not (pkg_dir / "client_money.py").exists()


# ---------------------------------------------------------------------------
# 3. CrmAllocationSnapshot table constraints & indexes
# ---------------------------------------------------------------------------


def test_duplicate_sequence_with_distinct_report_ids_succeeds(session):
    s1 = CrmAllocationSnapshot(
        trade_date=date(2026, 12, 10),
        sequence=1,
        report_id=str(uuid.uuid4()),
        document='{"seq": 1, "v": "a"}',
    )
    s2 = CrmAllocationSnapshot(
        trade_date=date(2026, 12, 11),
        sequence=1,
        report_id=str(uuid.uuid4()),
        document='{"seq": 1, "v": "b"}',
    )
    session.add_all([s1, s2])
    session.commit()
    assert session.query(CrmAllocationSnapshot).count() == 2


def test_duplicate_report_id_raises_integrity_error(session):
    shared_report_id = str(uuid.uuid4())
    s1 = CrmAllocationSnapshot(
        trade_date=date(2026, 12, 10),
        sequence=1,
        report_id=shared_report_id,
        document='{"seq": 1}',
    )
    s2 = CrmAllocationSnapshot(
        trade_date=date(2026, 12, 10),
        sequence=2,
        report_id=shared_report_id,
        document='{"seq": 2}',
    )
    session.add(s1)
    session.commit()

    session.add(s2)
    with pytest.raises(IntegrityError):
        session.commit()
    session.rollback()


def test_by_trade_date_created_at_index_present():
    index_names = {idx.name for idx in CrmAllocationSnapshot.__table__.indexes}
    assert "ix_crm_allocation_snapshots_trade_date" in index_names
    assert "by_trade_date_created_at" in index_names


# ---------------------------------------------------------------------------
# 4. latest_accepted_snapshot & latest_doc
# ---------------------------------------------------------------------------


def _add_snapshot(
    session,
    *,
    trade_date: date,
    sequence: int = 1,
    created_at: datetime,
    doc: dict,
    pc_status: str | None = None,
) -> CrmAllocationSnapshot:
    snap = CrmAllocationSnapshot(
        created_at=created_at,
        trade_date=trade_date,
        sequence=sequence,
        report_id=str(uuid.uuid4()),
        document=json.dumps(doc),
    )
    session.add(snap)
    session.flush()
    if pc_status is not None:
        session.add(
            PcAllocationStatus(
                snapshot_id=snap.id,
                checked_at=created_at,
                status=pc_status,
                errors="[]",
                warnings="[]",
            )
        )
        session.flush()
    return snap


def test_latest_accepted_snapshot_and_latest_doc_none_when_unchecked_or_rejected(session):
    assert ACCEPTED_PC_STATUSES == ("accepted", "accepted_with_warnings")
    repo = AllocationReportRepository(session)

    assert repo.latest_accepted_snapshot() is None
    assert latest_doc(session) is None

    _add_snapshot(
        session,
        trade_date=date(2026, 12, 10),
        created_at=datetime(2026, 12, 10, 9, 0, 0),
        doc={"tag": "unchecked"},
        pc_status=None,
    )
    _add_snapshot(
        session,
        trade_date=date(2026, 12, 10),
        created_at=datetime(2026, 12, 10, 10, 0, 0),
        doc={"tag": "rejected"},
        pc_status="rejected",
    )
    session.commit()

    assert repo.latest_accepted_snapshot() is None
    assert latest_doc(session) is None


def test_latest_accepted_snapshot_orders_by_created_at_desc_then_id_desc(session):
    repo = AllocationReportRepository(session)
    same_ts = datetime(2026, 12, 10, 11, 0, 0)

    s_older = _add_snapshot(
        session,
        trade_date=date(2026, 12, 9),
        created_at=datetime(2026, 12, 9, 11, 0, 0),
        doc={"tag": "older_accepted"},
        pc_status="accepted",
    )
    s_tie_first = _add_snapshot(
        session,
        trade_date=date(2026, 12, 10),
        created_at=same_ts,
        doc={"tag": "tie_first"},
        pc_status="accepted",
    )
    s_tie_second = _add_snapshot(
        session,
        trade_date=date(2026, 12, 10),
        created_at=same_ts,
        doc={"tag": "tie_second_warnings"},
        pc_status="accepted_with_warnings",
    )
    # Later rejected & unchecked snapshots must be ignored
    _add_snapshot(
        session,
        trade_date=date(2026, 12, 11),
        created_at=datetime(2026, 12, 11, 12, 0, 0),
        doc={"tag": "later_rejected"},
        pc_status="rejected",
    )
    _add_snapshot(
        session,
        trade_date=date(2026, 12, 11),
        created_at=datetime(2026, 12, 11, 13, 0, 0),
        doc={"tag": "later_unchecked"},
        pc_status=None,
    )
    session.commit()

    assert s_older.id < s_tie_first.id < s_tie_second.id

    got = repo.latest_accepted_snapshot()
    assert got is not None
    assert got.id == s_tie_second.id
    assert latest_doc(session) == {"tag": "tie_second_warnings"}


def test_latest_accepted_snapshot_respects_on_or_before(session):
    repo = AllocationReportRepository(session)

    s_dec_09 = _add_snapshot(
        session,
        trade_date=date(2026, 12, 9),
        created_at=datetime(2026, 12, 9, 10, 0, 0),
        doc={"tag": "dec_09"},
        pc_status="accepted",
    )
    _add_snapshot(
        session,
        trade_date=date(2026, 12, 11),
        created_at=datetime(2026, 12, 11, 10, 0, 0),
        doc={"tag": "dec_11"},
        pc_status="accepted_with_warnings",
    )
    session.commit()

    got = repo.latest_accepted_snapshot(on_or_before=date(2026, 12, 10))
    assert got is not None
    assert got.id == s_dec_09.id
    assert latest_doc(session, on_or_before=date(2026, 12, 10)) == {"tag": "dec_09"}

    assert repo.latest_accepted_snapshot(on_or_before=date(2026, 12, 8)) is None
    assert latest_doc(session, on_or_before=date(2026, 12, 8)) is None


# ---------------------------------------------------------------------------
# 5. client_accounts & sums
# ---------------------------------------------------------------------------


def test_client_accounts_and_sums(session):
    u1 = User(firebase_uid="uid-1", email="u1@example.com", portal=Portal.CLIENT)
    u2 = User(firebase_uid="uid-2", email="u2@example.com", portal=Portal.CLIENT)
    m1 = Model(name="Model A", status=ModelStatus.LIVE, code="MA")
    m2 = Model(name="Model B", status=ModelStatus.LIVE, code="MB")
    session.add_all([u1, u2, m1, m2])
    session.flush()

    session.add_all(
        [
            ClientIbAccount(user_id=u1.id, model_id=m1.id, book="dt", ib_account="U1001"),
            ClientIbAccount(user_id=u1.id, model_id=m1.id, book="pt", ib_account="U1002"),
            ClientIbAccount(user_id=u1.id, model_id=m2.id, book="dt", ib_account=None),
            ClientIbAccount(user_id=u2.id, model_id=m1.id, book="dt", ib_account="U2001"),
        ]
    )
    session.commit()

    accts = client_accounts(session, u1.id)
    assert accts == {"U1001", "U1002"}

    doc = {
        "accounts": [
            {
                "ib_account": "U1001",
                "model_code": "MA",
                "capital_usd": 500000.0,
                "account_value_usd": 525000.5,
            },
            {
                "ib_account": "U1002",
                "model_code": "MA",
                "capital_usd": 300000.0,
                "account_value_usd": 310000.25,
            },
            {
                "ib_account": "U2001",
                "model_code": "MB",
                "capital_usd": 900000.0,
                "account_value_usd": 950000.0,
            },
        ]
    }
    capital_sum, value_sum, by_model = sums(doc, accts)
    assert capital_sum == pytest.approx(800000.0)
    assert value_sum == pytest.approx(835000.75)
    assert by_model == {"MA": pytest.approx(835000.75)}


# ---------------------------------------------------------------------------
# 6. snapshots_for_trade_date
# ---------------------------------------------------------------------------


def test_snapshots_for_trade_date_orders_desc_and_excludes_other_dates(session):
    repo = AllocationReportRepository(session)
    target_day = date(2026, 12, 10)
    other_day = date(2026, 12, 9)
    tie_ts = datetime(2026, 12, 10, 10, 0, 0)

    _add_snapshot(
        session,
        trade_date=other_day,
        created_at=datetime(2026, 12, 10, 15, 0, 0),
        doc={"tag": "other_day"},
        pc_status="accepted",
    )
    s1 = _add_snapshot(
        session,
        trade_date=target_day,
        created_at=datetime(2026, 12, 10, 9, 0, 0),
        doc={"tag": "first"},
        pc_status="rejected",
    )
    s2 = _add_snapshot(
        session,
        trade_date=target_day,
        created_at=tie_ts,
        doc={"tag": "tie_low_id"},
        pc_status="accepted",
    )
    s3 = _add_snapshot(
        session,
        trade_date=target_day,
        created_at=tie_ts,
        doc={"tag": "tie_high_id_unchecked"},
        pc_status=None,
    )
    session.commit()

    rows = repo.snapshots_for_trade_date(target_day)
    assert [snap.id for snap, _ in rows] == [s3.id, s2.id, s1.id]
    assert rows[0][1] is None
    assert rows[1][1] is not None and rows[1][1].status == "accepted"
    assert rows[2][1] is not None and rows[2][1].status == "rejected"
