"""0054_crm_post_trade_allocations

Revision ID: d3f60a81c5e9
Revises: c7a91e4b2d86
Create Date: 2026-12-01 00:00:00.000000

CRM <-> PC contract v1.2: adds crm_post_trade_allocations, the versioned
post-trade allocation document the CRM publishes for PC to read (one row per
(trade_date, version)). Not signed yet; signing lands on its own branch.

Also adds crm_post_trade_allocation_checks, a CRM-internal table holding the
checker result for each allocation row. It is never granted to PC.

Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "d3f60a81c5e9"
down_revision: Union[str, Sequence[str], None] = "c7a91e4b2d86"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_OPTS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def upgrade() -> None:
    op.create_table(
        "crm_post_trade_allocations",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("version", mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column("document", mysql.LONGTEXT(), nullable=False),
        sa.CheckConstraint("JSON_VALID(document)"),
        sa.Index("by_trade_date", "trade_date"),
        sa.UniqueConstraint("trade_date", "version", name="one_per_version"),
        **_TABLE_OPTS,
    )
    op.create_table(
        "crm_post_trade_allocation_checks",
        sa.Column(
            "pta_id",
            mysql.BIGINT(unsigned=True),
            sa.ForeignKey("crm_post_trade_allocations.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("checked_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("errors", mysql.LONGTEXT(), nullable=False),
        sa.Column("warnings", mysql.LONGTEXT(), nullable=False),
        sa.CheckConstraint("JSON_VALID(errors)"),
        sa.CheckConstraint("JSON_VALID(warnings)"),
        **_TABLE_OPTS,
    )


def downgrade() -> None:
    op.drop_table("crm_post_trade_allocation_checks")
    op.drop_table("crm_post_trade_allocations")
