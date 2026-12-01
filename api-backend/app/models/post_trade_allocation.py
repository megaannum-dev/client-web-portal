"""Post-trade allocation models — CRM <-> PC contract v1.2 documents (migrations 0054/0055).

The legacy run/cell/portfolio tables were dropped in 0055.
"""
from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    Integer,
    Text,
    DateTime,
    ForeignKey,
    Index,
    String,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# ---------------------------------------------------------------------------
# CRM <-> PC contract v1.2 — crm_post_trade_allocations (+ CRM-only checks)
# ---------------------------------------------------------------------------
# Mirrors migration 0054. Variants keep MySQL types exact while letting sqlite
# create_all autoincrement the PK. created_at uses CURRENT_TIMESTAMP (the
# migration's CURRENT_TIMESTAMP(6) is MySQL-only); JSON_VALID checks live in
# the migration only.
_BIGINT_PK = BigInteger().with_variant(mysql.BIGINT(unsigned=True), "mysql").with_variant(
    Integer, "sqlite"
)
_LONGTEXT = Text().with_variant(mysql.LONGTEXT(), "mysql")
_DT6 = DateTime().with_variant(mysql.DATETIME(fsp=6), "mysql")


class CrmPostTradeAllocation(Base):
    __tablename__ = "crm_post_trade_allocations"
    __table_args__ = (
        Index("by_trade_date", "trade_date"),
        UniqueConstraint("trade_date", "version", name="one_per_version"),
    )

    id: Mapped[int] = mapped_column(_BIGINT_PK, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        _DT6, nullable=False, server_default=func.current_timestamp()
    )
    trade_date: Mapped[date] = mapped_column(Date, nullable=False)
    version: Mapped[int] = mapped_column(
        Integer().with_variant(mysql.INTEGER(unsigned=True), "mysql"), nullable=False
    )
    document: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)


class CrmPostTradeAllocationCheck(Base):
    """CRM-internal checker result per allocation row; never granted to PC."""

    __tablename__ = "crm_post_trade_allocation_checks"

    pta_id: Mapped[int] = mapped_column(
        _BIGINT_PK,
        ForeignKey("crm_post_trade_allocations.id", ondelete="CASCADE"),
        primary_key=True,
        autoincrement=False,
    )
    checked_at: Mapped[datetime] = mapped_column(_DT6, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    errors: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)
    warnings: Mapped[str] = mapped_column(_LONGTEXT, nullable=False)
