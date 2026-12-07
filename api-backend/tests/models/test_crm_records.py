# CRM contract v1.2 — crm_ib_differences, pc_order_splits, pc_record_status.
# Run: cd api-backend && .venv/Scripts/python.exe -m pytest -q tests/models/test_crm_records.py

from datetime import date, datetime

import pytest
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.models.crm_records import CrmIbDifference, PcOrderSplit, PcRecordStatus

NOW = datetime(2026, 12, 2, 12, 0, 0)


@pytest.fixture
def session():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine, expire_on_commit=False)()
    try:
        yield db
    finally:
        db.close()


def _split(ref="O-1", acct="U100"):
    return PcOrderSplit(
        order_ref=ref, trade_date=date(2026, 12, 1), strategy_code="S1",
        ib_account=acct, quantity=10, plan_digest="d" * 64, recorded_at=NOW,
    )


def _status(table="crm_ib_differences", row_id=1):
    return PcRecordStatus(
        crm_table=table, row_id=row_id, checked_at=NOW, status="ok", errors="[]", warnings="[]"
    )


def test_tables_in_metadata():
    for t in ("crm_ib_differences", "pc_order_splits", "pc_record_status"):
        assert t in Base.metadata.tables


def test_ib_difference_roundtrip(session):
    session.add(CrmIbDifference(trade_date=date(2026, 12, 1), document="{}"))
    session.commit()
    row = session.query(CrmIbDifference).one()
    assert row.id is not None and row.created_at is not None and row.document == "{}"


def test_order_split_roundtrip_and_duplicate_rejected(session):
    session.add(_split())
    session.commit()
    assert session.query(PcOrderSplit).one().quantity == 10
    session.add(_split())
    with pytest.raises(IntegrityError):
        session.commit()


def test_order_split_other_account_allowed(session):
    session.add_all([_split(acct="U100"), _split(acct="U200")])
    session.commit()
    assert session.query(PcOrderSplit).count() == 2


def test_record_status_roundtrip_and_duplicate_rejected(session):
    session.add(_status())
    session.commit()
    assert session.query(PcRecordStatus).one().report_id is None
    session.add(_status())
    with pytest.raises(IntegrityError):
        session.commit()


if __name__ == "__main__":
    import sys

    sys.exit(pytest.main([__file__, "-q"]))
