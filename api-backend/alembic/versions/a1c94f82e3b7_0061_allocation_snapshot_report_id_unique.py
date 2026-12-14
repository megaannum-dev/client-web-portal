"""0061_allocation_snapshot_report_id_unique

Revision ID: a1c94f82e3b7
Revises: e47c1b9a0d36
Create Date: 2026-12-14 00:00:00.000000

Replaces crm_allocation_snapshots.one_per_sequence unique constraint with
one_per_report_id (per-day sequence numbering allows repeated sequence values
across trade dates) and adds composite index by_trade_date_created_at on
(trade_date, created_at).

Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "a1c94f82e3b7"
down_revision: Union[str, Sequence[str], None] = "e47c1b9a0d36"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.drop_constraint("one_per_sequence", "crm_allocation_snapshots", type_="unique")
    op.create_unique_constraint("one_per_report_id", "crm_allocation_snapshots", ["report_id"])
    op.create_index("by_trade_date_created_at", "crm_allocation_snapshots", ["trade_date", "created_at"])


def downgrade() -> None:
    op.drop_index("by_trade_date_created_at", table_name="crm_allocation_snapshots")
    op.drop_constraint("one_per_report_id", "crm_allocation_snapshots", type_="unique")
    op.create_unique_constraint("one_per_sequence", "crm_allocation_snapshots", ["sequence"])
