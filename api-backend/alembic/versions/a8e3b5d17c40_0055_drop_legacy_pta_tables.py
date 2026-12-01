"""0055_drop_legacy_pta_tables

Revision ID: a8e3b5d17c40
Revises: d3f60a81c5e9
Create Date: 2026-12-01 00:00:00.000000

CRM contract v1.2 rework: the legacy post-trade-allocation run machinery and
the per-client portfolio tables have no app readers or writers left, so they
are dropped (children first):

  client_portfolio_run_deltas, daily_client_portfolios,
  post_trade_allocations, client_portfolios, post_trade_allocation_runs

The new store is crm_post_trade_allocations (0054).

DATA IS NOT RECOVERABLE BY downgrade(): it recreates the five tables EMPTY
with their final pre-drop definitions. Take a DB backup (db-backups/
convention) before applying.
"""

from typing import Sequence, Union

import sqlalchemy as sa

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a8e3b5d17c40"
down_revision: Union[str, Sequence[str], None] = "d3f60a81c5e9"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.drop_table("client_portfolio_run_deltas")
    op.drop_table("daily_client_portfolios")
    op.drop_table("post_trade_allocations")
    op.drop_table("client_portfolios")
    op.drop_table("post_trade_allocation_runs")


def downgrade() -> None:
    """Downgrade schema (empty tables; data is gone)."""
    op.create_table(
        "post_trade_allocation_runs",
        sa.Column("id", sa.Uuid(native_uuid=False), primary_key=True),
        sa.Column("trade_date", sa.String(8), nullable=False),
        sa.Column(
            "period_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("allocation_periods.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="completed"),
        sa.Column("trigger", sa.String(16), nullable=False),
        sa.Column("grand_total", sa.Numeric(28, 10), nullable=True),
        sa.Column("run_by", sa.String(255), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.UniqueConstraint("trade_date", name="uq_pta_runs_trade_date"),
    )

    op.create_table(
        "client_portfolios",
        sa.Column(
            "user_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("cash_deposit", sa.Numeric(28, 10), nullable=False, server_default="0"),
        sa.Column("amount_in_trade", sa.Numeric(28, 10), nullable=False, server_default="0"),
        sa.Column(
            "previous_amount_in_trade", sa.Numeric(28, 10), nullable=False, server_default="0"
        ),
        sa.Column(
            "last_run_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("post_trade_allocation_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )

    op.create_table(
        "post_trade_allocations",
        sa.Column(
            "run_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("post_trade_allocation_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "model_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("models.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("model_traded", sa.Numeric(28, 10), nullable=False),
        sa.Column("units", sa.Numeric(28, 10), nullable=False),
        sa.Column("units_total", sa.Numeric(28, 10), nullable=False),
        sa.Column("allocated", sa.Numeric(28, 10), nullable=False),
        sa.Column("pct", sa.Numeric(6, 3), nullable=False),
        sa.Column("ib_account", sa.String(255), nullable=True),
        sa.Column("model_name", sa.String(255), nullable=False),
        sa.Column("model_acct", sa.String(255), nullable=True),
    )
    op.create_index(
        "ix_post_trade_allocations_run_model",
        "post_trade_allocations",
        ["run_id", "model_id"],
    )

    op.create_table(
        "daily_client_portfolios",
        sa.Column(
            "run_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("post_trade_allocation_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("portfolio_amount", sa.Numeric(28, 10), nullable=False),
        sa.Column("trade_date", sa.String(8), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_daily_client_portfolios_user_date",
        "daily_client_portfolios",
        ["user_id", "trade_date"],
    )

    op.create_table(
        "client_portfolio_run_deltas",
        sa.Column(
            "run_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("post_trade_allocation_runs.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "user_id",
            sa.Uuid(native_uuid=False),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("delta", sa.Numeric(28, 10), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
