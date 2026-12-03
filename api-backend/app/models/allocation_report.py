"""Allocation report models — CRM <-> PC contract v1.2 (migration 0056).

crm_allocation_snapshots is written by the CRM; pc_allocation_status is
written by PC (INSERT-only login) and only read here.
"""
from datetime import date, datetime

from sqlalchemy import BigInteger, CHAR, Date, DateTime, Index, Integer, String, Text, UniqueConstraint, func
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# Same variant pattern as post_trade_allocation.py (sqlite create_all in tests).
_BIGINT_PK = BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(
    Integer, "sqlite"
)
_UINT = Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql")
_LONGTEXT = Text().with_variant(mysql.LONGTEXT(), "mysql")
_DT6 = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


class CrmAllocationSnapshot(Base):
    __tablename__ = "crm_allocation_snapshots"
    __table_args__ = (
        Index("ix_crm_allocation_snapshots_trade_date", "trade_date"),
        UniqueConstraint("sequence", name="one_per_sequence"),
    )

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        _DT6, nullable=False, server_default=func.current_timestamp()
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    sequence: Mapped[int] = mapped_column(_UINT, nullable=False)
    report_id: Mapped[str] = mapped_column(CHAR(36), nullable=False)
    document: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)


class PcAllocationStatus(Base):
    """PC's check result per snapshot. Read-only for the CRM."""

    __tablename__ = "pc_allocation_status"
    __table_args__ = (UniqueConstraint("snapshot_id", name="one_per_snapshot"),)

    # The kit DDL has no PK (only the unique key); SQLAlchemy needs one, so
    # snapshot_id is mapped as primary_key in the ORM only.
    snapshot_id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=False)
    checked_at: Mapped[datetime] = mapped_column(_DT6, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    errors: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)
    warnings: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)
