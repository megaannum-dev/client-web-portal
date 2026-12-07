"""0058_crm_ib_differences

Revision ID: c91a5e3d7b24
Revises: b7d41e9c2a58
Create Date: 2026-12-02 00:00:00.000000

CRM <-> PC contract v1.2: adds crm_ib_differences (CRM writes) and
pc_order_splits / pc_record_status (PC inserts into our DB, insert-only; the
CRM only reads them). The two pc_ tables have no primary key, as in the kit DDL.

Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "c91a5e3d7b24"
down_revision: Union[str, Sequence[str], None] = "b7d41e9c2a58"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_OPTS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def upgrade() -> None:
    op.create_table(
        "crm_ib_differences",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("document", mysql.LONGTEXT(), nullable=False),
        sa.CheckConstraint("JSON_VALID(document)"),
        sa.Index("by_trade_date", "trade_date"),
        **_TABLE_OPTS,
    )
    op.create_table(
        "pc_order_splits",
        sa.Column("order_ref", sa.String(64), nullable=False),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("strategy_code", sa.String(32), nullable=False),
        sa.Column("ib_account", sa.String(16), nullable=False),
        sa.Column("quantity", sa.BigInteger(), nullable=False),
        sa.Column("plan_digest", sa.String(64), nullable=False),
        sa.Column("recorded_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.UniqueConstraint("order_ref", "ib_account", name="one_per_account"),
        **_TABLE_OPTS,
    )
    op.create_table(
        "pc_record_status",
        sa.Column("crm_table", sa.String(64), nullable=False),
        sa.Column("row_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("report_id", sa.CHAR(36), nullable=True),
        sa.Column("report_type", sa.String(64), nullable=True),
        sa.Column("schema_version", sa.String(16), nullable=True),
        sa.Column("body_sha256", sa.CHAR(64), nullable=True),
        sa.Column("checked_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("errors", mysql.LONGTEXT(), nullable=False),
        sa.Column("warnings", mysql.LONGTEXT(), nullable=False),
        sa.CheckConstraint("JSON_VALID(errors)"),
        sa.CheckConstraint("JSON_VALID(warnings)"),
        sa.UniqueConstraint("crm_table", "row_id", name="one_per_row"),
        **_TABLE_OPTS,
    )


def downgrade() -> None:
    op.drop_table("pc_record_status")
    op.drop_table("pc_order_splits")
    op.drop_table("crm_ib_differences")
