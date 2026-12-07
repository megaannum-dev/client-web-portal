"""0056_crm_allocation_snapshots

Revision ID: e5b72c9a4d13
Revises: a8e3b5d17c40
Create Date: 2026-12-02 00:00:00.000000

CRM <-> PC contract v1.2: adds crm_allocation_snapshots (CRM writes) and
pc_allocation_status (PC inserts, CRM reads). Also adds models.code and
models.permissions, and client_profiles.client_ref (opaque client id carried
in CRM documents; backfilled here for existing rows).

Hand-written; do not autogenerate. The agent does not run this revision.
"""

import secrets
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import mysql

revision: str = "e5b72c9a4d13"
down_revision: Union[str, Sequence[str], None] = "a8e3b5d17c40"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE_OPTS = dict(mysql_engine="InnoDB", mysql_charset="utf8mb4", mysql_collate="utf8mb4_bin")
_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"


def _new_ref() -> str:  # duplicated from app.models.users: migrations don't import app code
    return "C-" + "".join(secrets.choice(_ALPHABET) for _ in range(8))


def upgrade() -> None:
    op.create_table(
        "crm_allocation_snapshots",
        sa.Column("id", mysql.BIGINT(unsigned=True), autoincrement=True, primary_key=True),
        sa.Column(
            "created_at",
            mysql.DATETIME(fsp=6),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP(6)"),
        ),
        sa.Column("trade_date", sa.Date(), nullable=False),
        sa.Column("sequence", mysql.INTEGER(unsigned=True), nullable=False),
        sa.Column("report_id", sa.CHAR(36), nullable=False),
        sa.Column("document", mysql.LONGTEXT(), nullable=False),
        sa.CheckConstraint("JSON_VALID(document)"),
        sa.Index("by_trade_date", "trade_date"),
        sa.UniqueConstraint("sequence", name="one_per_sequence"),
        **_TABLE_OPTS,
    )
    op.create_table(
        "pc_allocation_status",
        sa.Column("snapshot_id", mysql.BIGINT(unsigned=True), nullable=False),
        sa.Column("checked_at", mysql.DATETIME(fsp=6), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("errors", mysql.LONGTEXT(), nullable=False),
        sa.Column("warnings", mysql.LONGTEXT(), nullable=False),
        sa.CheckConstraint("JSON_VALID(errors)"),
        sa.CheckConstraint("JSON_VALID(warnings)"),
        sa.UniqueConstraint("snapshot_id", name="one_per_snapshot"),
        **_TABLE_OPTS,
    )

    op.add_column("models", sa.Column("code", sa.String(10), nullable=True))
    op.create_unique_constraint("uq_models_code", "models", ["code"])
    op.add_column("models", sa.Column("permissions", sa.JSON(), nullable=True))

    op.add_column("client_profiles", sa.Column("client_ref", sa.String(32), nullable=True))
    bind = op.get_bind()
    cp = sa.table("client_profiles", sa.column("user_id"), sa.column("client_ref"))
    used: set[str] = set()
    for (uid,) in bind.execute(sa.select(cp.c.user_id)).fetchall():
        ref = _new_ref()
        while ref in used:
            ref = _new_ref()
        used.add(ref)
        bind.execute(sa.update(cp).where(cp.c.user_id == uid).values(client_ref=ref))
    op.alter_column("client_profiles", "client_ref", existing_type=sa.String(32), nullable=False)
    op.create_unique_constraint("uq_client_profiles_client_ref", "client_profiles", ["client_ref"])


def downgrade() -> None:
    op.drop_constraint("uq_client_profiles_client_ref", "client_profiles", type_="unique")
    op.drop_column("client_profiles", "client_ref")
    op.drop_column("models", "permissions")
    op.drop_constraint("uq_models_code", "models", type_="unique")
    op.drop_column("models", "code")
    op.drop_table("pc_allocation_status")
    op.drop_table("crm_allocation_snapshots")
