# pc_allocation_approvals (contract v1.2) and pc_ib_links (PC-supplied, 2026-12-01).
# Run: cd api-backend && .venv/Scripts/python.exe -m pytest -q tests/models/test_pc_contract_tables.py

from datetime import date, datetime
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.allocation_report import ApprovalKind, PcAllocationApproval
from app.models.pc_data import LinkClass, PcIbLink

NOW = datetime(2026, 12, 3, 12, 0, 0)


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(
        engine, tables=[PcAllocationApproval.__table__, PcIbLink.__table__]
    )
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield db
    finally:
        db.close()


def _approval(kind="approved", who="pm@example.com"):
    return PcAllocationApproval(
        trade_date=date(2026, 12, 3), at=NOW, kind=kind, plan_digest="d" * 64,
        snapshot_id=None, who=who, role="PM", note="",
    )


def _link(n, link_class, source_event_id):
    return PcIbLink(
        link_id=f"{n}" * 64, link_rule="pc-ib-v1", scope_key="pc-production-stack-v1",
        trade_date_et=date(2026, 12, 3), account_id="U100", link_class=link_class,
        source_event_id=source_event_id, ib_trade_id=f"T{n}", symbol="AAPL",
        quantity_signed=Decimal("1"), price=Decimal("10"), load_batch_id="b" * 32,
        source_snapshot_utc=NOW, loaded_at_utc=NOW,
    )


def test_approval_kind_values():
    assert {k.value for k in ApprovalKind} == {
        "approved", "signed_first", "carried", "risk_reduced", "waiting", "expired",
    }


def test_approval_roundtrip_and_duplicate_rejected(session):
    session.add(_approval())
    session.commit()
    assert session.query(PcAllocationApproval).one().snapshot_id is None
    session.add(_approval())
    with pytest.raises(IntegrityError):
        session.commit()


def test_one_link_per_class(session):
    session.add_all([
        _link(1, LinkClass.pc.value, "a" * 64),
        _link(2, LinkClass.manual.value, None),
        _link(3, LinkClass.pc_only.value, "c" * 64),
    ])
    session.commit()
    assert session.query(PcIbLink).count() == 3


def test_duplicate_source_event_id_rejected(session):
    session.add(_link(1, "pc", "a" * 64))
    session.commit()
    session.add(_link(2, "pc", "a" * 64))
    with pytest.raises(IntegrityError):
        session.commit()
