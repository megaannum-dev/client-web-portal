"""0063_ib_flex_sync_state

Revision ID: c4e91f2a8b73
Revises: b2d8e4f19a63
Create Date: 2026-12-22 00:00:00.000000

Adds ib_flex_sync_state to track per-trade-date IB Flex XML sync/validation
hashes so unchanged or previously failed XML payloads are not reprocessed.
Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "c4e91f2a8b73"
down_revision: Union[str, Sequence[str], None] = "b2d8e4f19a63"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_OPTS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")


def upgrade() -> None:
    op.create_table(
        "ib_flex_sync_state",
        sa.Column("trade_date", sa.Date(), primary_key=True),
        sa.Column("xml_sha256", sa.CHAR(64), nullable=True),
        sa.Column("failed_sha256", sa.CHAR(64), nullable=True),
        sa.Column("validated_at", mysql.DATETIME(fsp=6), nullable=True),
        sa.Column(
            "synced_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        ),
        **_TABLE_OPTS,
    )


def downgrade() -> None:
    op.drop_table("ib_flex_sync_state")
