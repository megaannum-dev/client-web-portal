"""PM workspace models — trading models & client subscriptions (feature 006)."""
import enum
import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Enum as SAEnum,
    ForeignKey,
    Index,
    Integer,
    JSON,
    Numeric,
    String,
    CheckConstraint,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base

# decimal fraction: 0.020000 = 2% (proposal 020, DB-2) -- frozen seam § 4.1(a)
_FEE_COMMENT = "decimal fraction: 0.020000 = 2% (proposal 020, DB-2)"


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class ModelStatus(str, enum.Enum):
    LIVE = "live"
    DRAFT = "draft"
    DELETED = "deleted"


class PeriodStatus(str, enum.Enum):
    OPEN = "open"
    CONFIRMED = "confirmed"


class ModelChangeKind(str, enum.Enum):
    CREATED = "created"
    EDITED = "edited"
    PUBLISHED = "published"
    MATERIAL_UPLOADED = "material_uploaded"
    DELETED = "deleted"


class SymbolAuditOp(str, enum.Enum):
    ADDED = "added"
    DEACTIVATED = "deactivated"
    ACTIVATED = "activated"
    REMOVED = "removed"


# ---------------------------------------------------------------------------
# DB-1 — models
# ---------------------------------------------------------------------------


class Model(Base):
    __tablename__ = "models"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    model_size: Mapped[Decimal | None] = mapped_column(Numeric(28, 10), nullable=True)
    # Risk-management business cap on the model — deliberately NOT derived
    # from model_size. model_size prices ONE UNIT and is load-bearing
    # allocation-matrix arithmetic (SUM(cs.multiplier * m.model_size), frozen
    # into allocation_model_snapshots at confirm time); model_limit is an
    # unrelated business fact that merely shares a currency unit (D-9,
    # proposal 018 B-5). PLACEHOLDER COLUMN ONLY (proposal 018 Non-Goals): no
    # form, no route, no service write path exists for this anywhere in the
    # codebase as of this proposal -- the exact rule for setting it is
    # pending a risk-management SOP from stakeholders. Stays NULL forever
    # until a future, separate proposal builds an authoring path.
    model_limit: Mapped[Decimal | None] = mapped_column(Numeric(28, 10), nullable=True)
    category: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    subscription_redemption: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[ModelStatus] = mapped_column(
        SAEnum(
            ModelStatus,
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        server_default="draft",
    )
    version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    # Master IB account this model trades through (ib-account-relations rework).
    # Distinct from ClientIbAccount.ib_account, which is the per-client
    # account for that client's subscription to this model.
    master_ib_account: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Books a subscribed client must hold an account in. Stored codes only:
    # dt = Day Trade, pt = Position Trade, inb = Investment Book.
    # Existing rows backfill to ["dt"]. Frozen once the model is live.
    required_books: Mapped[list[str]] = mapped_column(
        JSON, nullable=False, default=lambda: ["dt"]
    )
    # Contract v1.2: short strategy code PC keys on, and the model's permission
    # strings. Both nullable until PM sets them.
    code: Mapped[str | None] = mapped_column(String(10), nullable=True)
    permissions: Mapped[list[str] | None] = mapped_column(JSON, nullable=True)
    description:   Mapped[str | None]      = mapped_column(Text, nullable=True)
    underlyings:   Mapped[str | None]      = mapped_column(Text, nullable=True)
    risk:          Mapped[str | None]      = mapped_column(Text, nullable=True)
    liquidity:     Mapped[str | None]      = mapped_column(String(255), nullable=True)
    reporting:     Mapped[str | None]      = mapped_column(String(255), nullable=True)
    nav_perf:      Mapped[str | None]      = mapped_column(String(255), nullable=True)
    mgmt_fee:      Mapped[Decimal | None]  = mapped_column(
        Numeric(9, 6), nullable=True, comment=_FEE_COMMENT
    )
    incentive_fee: Mapped[Decimal | None]  = mapped_column(
        Numeric(9, 6), nullable=True, comment=_FEE_COMMENT
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    symbols: Mapped[list["ModelSymbol"]] = relationship(
        "ModelSymbol",
        back_populates="model",
        cascade="all, delete-orphan",
        lazy="selectin",
    )

    __table_args__ = (
        Index("ix_models_status", "status"),
        Index("ix_models_updated_at", "updated_at"),  # DB-6
        UniqueConstraint("code", name="uq_models_code"),
    )


# ---------------------------------------------------------------------------
# DB-1a — model_materials
# ---------------------------------------------------------------------------


class ModelMaterial(Base):
    __tablename__ = "model_materials"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    version_no: Mapped[int] = mapped_column(
        Integer(),
        nullable=False,
        server_default="0",
    )
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    storage_key: Mapped[str | None] = mapped_column(String(512), nullable=True)
    content_type: Mapped[str | None] = mapped_column(String(128), nullable=True)
    uploaded_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        UniqueConstraint("model_id", "version", name="uq_model_materials_model_version"),
    )


# ---------------------------------------------------------------------------
# DB-1b — model_changes
# ---------------------------------------------------------------------------


class ModelChange(Base):
    __tablename__ = "model_changes"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    kind: Mapped[ModelChangeKind] = mapped_column(
        SAEnum(
            ModelChangeKind,
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    detail: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (Index("ix_model_changes_model_id", "model_id"),)


# ---------------------------------------------------------------------------
# DB-3 — client_subscriptions
# ---------------------------------------------------------------------------


class ClientSubscription(Base):
    __tablename__ = "client_subscriptions"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        primary_key=True,
    )
    multiplier: Mapped[Decimal] = mapped_column(
        Numeric(28, 10), nullable=False, server_default="1"
    )
    # --- NEW (013 / DB-5) --------------------------------------------------
    # NULL = inherit Model.mgmt_fee / Model.incentive_fee (the model's own
    # default). Set ONLY when the client's onboarding-captured fee diverges
    # from that default (Backend C-5's compare-and-set at approve). This is
    # never a calculated value — see proposal D-6 / Non-Goals.
    mgmt_fee_override: Mapped[Decimal | None] = mapped_column(
        Numeric(9, 6), nullable=True, comment=_FEE_COMMENT
    )
    incentive_fee_override: Mapped[Decimal | None] = mapped_column(
        Numeric(9, 6), nullable=True, comment=_FEE_COMMENT
    )
    # ------------------------------------------------------------------------
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        Index("ix_client_subscriptions_model_id", "model_id"),
        Index("ix_client_subscriptions_updated_at", "updated_at"),  # DB-6
    )


# ---------------------------------------------------------------------------
# DB-new — client_ib_accounts (ib-account-relations rework)
# ---------------------------------------------------------------------------


class ClientIbAccount(Base):
    """A client's IB account for one book of one model. Distinct from
    Model.master_ib_account (the model's own trading account) and, unlike
    client_subscriptions, this row is NOT FK'd to the subscription itself --
    only to users/models -- so it deliberately survives a client
    unsubscribing (client_subscriptions row deleted). It is only removed if
    the user or model is actually deleted. One client holds one permanent
    account per (model, book)."""

    __tablename__ = "client_ib_accounts"

    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        primary_key=True,
    )
    # dt, pt, or inb. Part of the primary key: a client can hold a different
    # account for each book the model requires.
    book: Mapped[str] = mapped_column(String(3), primary_key=True)
    # Nullable during rollout; a follow-up can require it once every
    # (client, model, book) triple has an assigned account.
    ib_account: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        Index("ix_client_ib_accounts_model_id", "model_id"),
        # Mirrors migration 0034 (9d1c4a7e6b52), applied in prod but missing
        # from this ORM model until now -- every test DB is built from this
        # metadata via create_all(), so without it no test can prove a
        # duplicate ib_account is actually rejected at the DB level.
        UniqueConstraint("ib_account", name="uq_client_ib_accounts_ib_account"),
        CheckConstraint(
            "book IN ('dt', 'pt', 'inb')",
            name="ck_client_ib_accounts_book",
        ),
    )


# ---------------------------------------------------------------------------
# DB-4 — allocation_periods
# ---------------------------------------------------------------------------


class AllocationPeriod(Base):
    __tablename__ = "allocation_periods"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    label: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[PeriodStatus] = mapped_column(
        SAEnum(
            PeriodStatus,
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
        server_default="open",
    )
    confirmed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    confirmed_by: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        onupdate=func.now(),
    )

    __table_args__ = (
        UniqueConstraint("label", name="uq_allocation_periods_label"),
        Index("ix_allocation_periods_status", "status"),
    )


# ---------------------------------------------------------------------------
# DB-5 — allocation_model_snapshots
# ---------------------------------------------------------------------------


class AllocationModelSnapshot(Base):
    __tablename__ = "allocation_model_snapshots"

    period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("allocation_periods.id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("users.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        primary_key=True,
    )
    multiplier: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)
    ib_account: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # Per-book whole-dollar USD split frozen at confirm time, e.g.
    # {"dt": 33333, "pt": 33333, "inb": 33334}. NULL for legacy snapshots
    # (which fall back to default even split).
    book_capital: Mapped[dict[str, int] | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_allocation_model_snapshots_model_id", "model_id"),
    )


# ---------------------------------------------------------------------------
# DB-new — model_symbols
# ---------------------------------------------------------------------------


class ModelSymbol(Base):
    __tablename__ = "model_symbols"

    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        primary_key=True,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False, primary_key=True)
    weight: Mapped[Decimal | None] = mapped_column(Numeric(28, 10), nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default=text("1"))

    model: Mapped["Model"] = relationship("Model", back_populates="symbols")


# ---------------------------------------------------------------------------
# DB-2 — model_symbol_audit
# ---------------------------------------------------------------------------


class ModelSymbolAudit(Base):
    __tablename__ = "model_symbol_audit"

    id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False), primary_key=True, default=uuid.uuid4
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        nullable=False,
    )
    symbol: Mapped[str] = mapped_column(String(32), nullable=False)
    op: Mapped[SymbolAuditOp] = mapped_column(
        SAEnum(
            SymbolAuditOp,
            native_enum=False,
            values_callable=lambda e: [m.value for m in e],
        ),
        nullable=False,
    )
    note: Mapped[str | None] = mapped_column(String(255), nullable=True)
    actor: Mapped[str | None] = mapped_column(String(255), nullable=True)
    version: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )

    __table_args__ = (
        Index("ix_model_symbol_audit_model_symbol", "model_id", "symbol"),
    )


# ---------------------------------------------------------------------------
# DB-new — allocation_period_models  (B-4: normalize model_size out of snapshots)
# ---------------------------------------------------------------------------


class AllocationPeriodModel(Base):
    __tablename__ = "allocation_period_models"

    period_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("allocation_periods.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_id: Mapped[uuid.UUID] = mapped_column(
        Uuid(native_uuid=False),
        ForeignKey("models.id", ondelete="CASCADE"),
        primary_key=True,
    )
    model_name: Mapped[str] = mapped_column(String(255), nullable=False)
    model_size: Mapped[Decimal] = mapped_column(Numeric(28, 10), nullable=False)