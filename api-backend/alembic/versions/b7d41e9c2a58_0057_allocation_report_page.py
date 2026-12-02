"""0057_allocation_report_page

Revision ID: b7d41e9c2a58
Revises: e5b72c9a4d13
Create Date: 2026-12-02 00:00:00.000000

Data-only. Seeds page_access for pm.allocation-report (view the daily allocation
report draft and history; edit = approve and sign it): PM 'edit', MOBO 'edit', ADMIN 'edit'.

Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "b7d41e9c2a58"
down_revision: Union[str, Sequence[str], None] = "e5b72c9a4d13"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.execute(
        """
        INSERT INTO page_access (page_id, role, level) VALUES
          ('pm.allocation-report', 'PM',   'edit'),
          ('pm.allocation-report', 'MOBO', 'edit'),
          ('pm.allocation-report', 'ADMIN', 'edit')
        """
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.execute("DELETE FROM page_access WHERE page_id = 'pm.allocation-report'")
