"""Post-trade allocation models — run header, per-cell records, client portfolios (feature 011)."""
import enum
import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Date,
    Integer,
    Text,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Numeric,
    String,
    UniqueConstraint,
    Uuid,
    func,
)
from sqlalchemy.dialects import mysql
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class RunStatus(str, enum.Enum):
    COMPLETED = "completed"
    EMPTY = "empty"
    FAILED = "failed"


class RunTrigger(str, enum.Enum):
    SCHEDULED = "scheduled"
    MANUAL = "manual"


# ---------------------------------------------------------------------------
# DB-1 — post_trade_allocation_runs
# ---------------------------------------------------------------------------


class PostTradeAllocationRun(Base):
    __tablename__ = "post_trade_allocation_runs"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    trade_date: Mapped[str] = mapped_column(String(8), nullable=False)  # IB ET YYYYMMDD token (B-4)
    period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("allocation_periods.id", ondelete="CASCADE"),
        nullable=False,
    )
    status: Mapped[RunStatus] = mapped_column(
        SAEnum(RunStatus, native_enum=False, values_callable=lambda e: [m.value for m in e]),
        nullable=False,
        server_default="completed",
    )
    trigger: Mapped[RunTrigger] = mapped_column(
        SAEnum(RunTrigger, native_enum=False, values_callable=lambda e: [m.value for m in e]),
        nullable=False,
    )
    grand_total: Mapped[Decimal | None] = mapped_column(Numeric(28, 10), nullable=True)
    run_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        # One run session per date (unit A4) -- replaces the old non-unique
        # ix_post_trade_allocation_runs_trade_date index (migration 0044).
        UniqueConstraint("trade_date", name="uq_pta_runs_trade_date"),
    )


# ---------------------------------------------------------------------------
# DB-2 — post_trade_allocations (per-cell records)
# ---------------------------------------------------------------------------


class PostTradeAllocation(Base):
    __tablename__ = "post_trade_allocations"

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("post_trade_allocation_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_traded: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)  # signed (D-3)
    units: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)  # frozen multiplier
    units_total: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    allocated: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)  # signed (D-3, D-7)
    pct: Mapped[Decimal] = mapped_column(Numeric(6, 3), nullable=False)
    ib_account: Mapped[str | None] = mapped_column(String(255), nullable=True)
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    model_acct: Mapped[str | None] = mapped_column(String(255), nullable=True)

    __table_args__ = (
        Index("ix_post_trade_allocations_run_model", "run_id", "model_id"),
    )


# ---------------------------------------------------------------------------
# DB-3 — client_portfolios (three-column balance)
# ---------------------------------------------------------------------------


# Invariant (proposal 018, B-3): a row here is NOT guaranteed to exist for
# every client. Rows are seeded at intake by 014 C-9
# (app/libs/onboarding/repository.py); clients onboarded before that flow
# has none. The Backend layer MUST treat a missing row as
# cash_deposit = amount_in_trade = previous_amount_in_trade = 0,
# updated_at = None -- never a 404. Backfilling zero rows for pre-existing
# clients is explicitly rejected: it would write rows the intake flow itself
# expects to create, and would misrepresent "never onboarded through 014"
# as "onboarded with a zero balance".
class ClientPortfolio(Base):
    __tablename__ = "client_portfolios"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    cash_deposit: Mapped[Decimal] = mapped_column(
        Numeric(28, 10), nullable=False, server_default="0"
    )  # static; NOT written by this proposal (see Behavior)
    amount_in_trade: Mapped[Decimal] = mapped_column(
        Numeric(28, 10), nullable=False, server_default="0"
    )  # signed (D-3); updated by every non-empty run
    previous_amount_in_trade: Mapped[Decimal] = mapped_column(
        Numeric(28, 10), nullable=False, server_default="0"
    )  # snapshot of amount_in_trade before the last run
    last_run_id: Mapped[uuid.UUID | None] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("post_trade_allocation_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )


# ---------------------------------------------------------------------------
# DB-4 — client_portfolio_run_deltas (per-run delta ledger)
# ---------------------------------------------------------------------------


class ClientPortfolioRunDelta(Base):
    __tablename__ = "client_portfolio_run_deltas"

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("post_trade_allocation_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # signed (D-3) — exact per-run delta applied to ClientPortfolio.amount_in_trade
    # at write time; survives later runs overwriting previous_amount_in_trade
    delta: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


# ---------------------------------------------------------------------------
# daily_client_portfolios (per-run running portfolio total)
# ---------------------------------------------------------------------------


# Private to the post-trade-allocation module: the allocation run is the only
# writer, and the only reader is this module's own repository, computing the
# next running total for the following run. No route, no schema, no other
# libs/ package, neither frontend, and explicitly NOT onboarding or
# allotment/redemption reads or writes this table. Do not re-point the
# client-portal history endpoint at it -- that endpoint reads
# client_portfolio_run_deltas, which keeps its table and rows (still written
# up to the cutover, then read-only) precisely so this table can stay private.
class DailyClientPortfolio(Base):
    __tablename__ = "daily_client_portfolios"

    run_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("post_trade_allocation_runs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # signed (D-3) -- running total AFTER this run; can decrease on a losing day
    portfolio_amount: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    trade_date: Mapped[str] = mapped_column(String(8), nullable=False)  # denormalised, YYYYMMDD
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_daily_client_portfolios_user_date", "user_id", "trade_date"),
    )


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
