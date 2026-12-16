"""Allocation report models — CRM <-> PC contract v1.2 (migration 0056).

crm_allocation_snapshots is written by the CRM; pc_allocation_status is
written by PC (INSERT-only login) and only read here.
"""
from datetime import date, datetime
from enum import Enum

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
        Index("by_trade_date_created_at", "trade_date", "created_at"),
        UniqueConstraint("report_id", name="one_per_report_id"),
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


class ApprovalKind(str, Enum):
    """Event kinds in contract v1.2. Unknown values are still stored as raw strings."""

    approved = "approved"
    signed_first = "signed_first"
    carried = "carried"
    risk_reduced = "risk_reduced"
    waiting = "waiting"
    expired = "expired"


class PcAllocationApproval(Base):
    """One event in a trade date's plan. Read-only for the CRM; PC inserts.

    kind is a plain string (not SQLAlchemy Enum, no CHECK): PC owns the table.
    Values per contract v1.2 are listed in ApprovalKind; unknown ones still store.
    """

    __tablename__ = "pc_allocation_approvals"
    __table_args__ = (UniqueConstraint("trade_date", "at", "kind", "who", name="one_event"),)

    # The kit DDL has no PK (only the unique key); mapped as primary_key in the ORM only.
    trade_date: Mapped[date] = mapped_column(Date, primary_key=True)
    at: Mapped[datetime] = mapped_column(_DT6, primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    plan_digest: Mapped[str] = mapped_column(CHAR(64), nullable=False)
    snapshot_id: Mapped[int | None] = mapped_column(_BIGINT_PK, nullable=True, autoincrement=False)
    who: Mapped[str] = mapped_column(String(255), primary_key=True)
    role: Mapped[str] = mapped_column(String(64), nullable=False)
    note: Mapped[str] = mapped_column(String(500), nullable=False)
