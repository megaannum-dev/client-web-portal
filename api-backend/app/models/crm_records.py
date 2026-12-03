"""IB-difference contract tables — CRM <-> PC contract v1.2 (migration 0058).

crm_ib_differences is written by the CRM; pc_order_splits and pc_record_status
are inserted by PC and only read here.
"""
from datetime import date, datetime
from typing import Optional

from sqlalchemy import BigInteger, CHAR, Date, Index, String, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base
from app.models.allocation_report import _BIGINT_PK, _DT6, _LONGTEXT


class CrmIbDifference(Base):
    __tablename__ = "crm_ib_differences"
    __table_args__ = (Index("ix_crm_ib_differences_trade_date", "trade_date"),)

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        _DT6, nullable=False, server_default=func.current_timestamp()
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    document: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)


# The kit DDL has no PK on the two PC tables (only the unique key); SQLAlchemy
# needs one, so the unique-key columns are mapped as primary_key in the ORM only.
class PcOrderSplit(Base):
    """PC's per-account order split. Read-only for the CRM."""

    __tablename__ = "pc_order_splits"
    __table_args__ = (UniqueConstraint("order_ref", "ib_account", name="one_per_account"),)

    order_ref: Mapped[str] = mapped_column(String(64), primary_key=True)
    ib_account: Mapped[str] = mapped_column(String(16), primary_key=True)
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    strategy_code: Mapped[str] = mapped_column(String(32), nullable=False)
    quantity: Mapped[int] = mapped_column(BigInteger, nullable=False)
    plan_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    recorded_at: Mapped[datetime] = mapped_column(_DT6, nullable=False)


class PcRecordStatus(Base):
    """PC's check result per CRM row. Read-only for the CRM."""

    __tablename__ = "pc_record_status"
    __table_args__ = (UniqueConstraint("crm_table", "row_id", name="one_per_row"),)

    crm_table: Mapped[str] = mapped_column(String(64), primary_key=True)
    row_id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=False)
    report_id: Mapped[Optional[str]] = mapped_column(CHAR(36), nullable=True)
    report_type: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    schema_version: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    body_sha256: Mapped[Optional[str]] = mapped_column(CHAR(64), nullable=True)
    checked_at: Mapped[datetime] = mapped_column(_DT6, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    errors: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)
    warnings: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)
