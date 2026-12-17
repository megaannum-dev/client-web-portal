"""0062_snapshot_book_capital

Revision ID: b2d8e4f19a63
Revises: a1c94f82e3b7
Create Date: 2026-12-17 00:00:00.000000

Adds nullable JSON column book_capital to allocation_model_snapshots so each
confirmed period freezes per-book whole-dollar capital distributions.
Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "b2d8e4f19a63"
down_revision: Union[str, Sequence[str], None] = "a1c94f82e3b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "allocation_model_snapshots",
        sa.Column("book_capital", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("allocation_model_snapshots", "book_capital")
