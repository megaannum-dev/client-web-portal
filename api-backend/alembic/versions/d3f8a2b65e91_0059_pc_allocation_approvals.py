"""0059_pc_allocation_approvals

Revision ID: d3f8a2b65e91
Revises: c91a5e3d7b24
Create Date: 2026-12-03 00:00:00.000000

CRM <-> PC contract v1.2: adds pc_allocation_approvals, the seventh contract
table (PC inserts one row per event in a trade date's plan; the CRM only reads
it). No primary key and no CHECK on kind, as in the kit DDL: PC owns the table.

Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "d3f8a2b65e91"
down_revision: Union[str, Sequence[str], None] = "c91a5e3d7b24"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_OPTS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def upgrade() -> None:
    op.create_table(
        "pc_allocation_approvals",
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("plan_digest", sa.CHAR(64), nullable=False),
        sa.Column("snapshot_id", mysql.BIGINT(unsigned=True), nullable=True),
        sa.Column("who", sa.String(255), nullable=False),
        sa.Column("role", sa.String(64), nullable=False),
        sa.Column("note", sa.String(500), nullable=False),
        sa.UniqueConstraint("trade_date", "at", "kind", "who", name="one_event"),
        **_TABLE_OPTS,
    )


def downgrade() -> None:
    op.drop_table("pc_allocation_approvals")
