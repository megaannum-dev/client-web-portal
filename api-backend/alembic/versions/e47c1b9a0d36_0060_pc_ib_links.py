"""0060_pc_ib_links

Revision ID: e47c1b9a0d36
Revises: d3f8a2b65e91
Create Date: 2026-12-03 00:00:00.000000

pc_ib_links: links each IB Flex execution to a pc_trades row (link_class pc /
manual / pc_only). Supplied by the PC team (file pc_ib_links.sql, 2026-12-01);
NOT part of contract v1.2.

The DDL below is PC's CREATE TABLE kept VERBATIM (comments, CHECKs,
utf8mb4_unicode_ci, key names): PC reads `SHOW CREATE TABLE pc_ib_links` back
through pc_ingest and pins its SHA-256 (LINKS_DDL_SHA256) before writing. Never
ALTER this table without PC re-pinning.

The GRANT SELECT, INSERT ON pc_ib_links TO pc_ingest is applied by hand (host
per PC's file), not here.

Hand-written; do not autogenerate. The agent does not run this revision.
"""

from typing import Sequence, Union

from alembic import op

revision: str = "e47c1b9a0d36"
down_revision: Union[str, Sequence[str], None] = "d3f8a2b65e91"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_DDL = """
CREATE TABLE pc_ib_links (
  link_id              CHAR(64)       NOT NULL,                 -- sha256 of the rule, the side and its id
  link_rule            VARCHAR(16)    NOT NULL,                 -- pc-ib-v1
  scope_key            VARCHAR(64)    NOT NULL,                 -- pc-production-stack-v1, as pc_trades
  trade_date_et        DATE           NOT NULL,                 -- IB's trade date (New York)
  account_id           VARCHAR(16)    NOT NULL,
  link_class           VARCHAR(8)     NOT NULL,
  source_event_id      CHAR(64)       NULL,                     -- pc_trades.source_event_id; NULL for manual
  ib_trade_id          VARCHAR(32)    NULL,                     -- Flex tradeID; NULL for pc_only
  ib_exec_id           VARCHAR(64)    NULL,                     -- Flex execID / ibExecID
  ib_order_id          VARCHAR(32)    NULL,                     -- Flex orderID / ibOrderID (IB's, not LEAN's)
  ib_order_reference   VARCHAR(255)   NULL,                     -- Flex orderReference, as IB carries it
  ib_transaction_type  VARCHAR(32)    NULL,                     -- ExchTrade, BookTrade, ...
  executed_at_utc      DATETIME(6)    NULL,                     -- IB's time (PC's for pc_only)
  symbol               VARCHAR(64)    NOT NULL,
  quantity_signed      DECIMAL(20,8)  NOT NULL,
  price                DECIMAL(20,8)  NOT NULL,
  seconds_apart        INT            NULL,                     -- PC's time minus IB's, for 'pc'
  load_batch_id        CHAR(32)       NOT NULL,
  source_snapshot_utc  DATETIME(6)    NOT NULL,
  loaded_at_utc        DATETIME(6)    NOT NULL,
  PRIMARY KEY (link_id),
  UNIQUE KEY one_link_per_pc_trade (source_event_id),
  UNIQUE KEY one_link_per_ib_trade (account_id, ib_trade_id),
  KEY by_day (scope_key, trade_date_et),
  CONSTRAINT pc_ib_links_class CHECK (link_class IN ('pc', 'manual', 'pc_only')),
  CONSTRAINT pc_ib_links_sides CHECK (
    (link_class = 'pc'      AND source_event_id IS NOT NULL AND ib_trade_id IS NOT NULL) OR
    (link_class = 'manual'  AND source_event_id IS NULL     AND ib_trade_id IS NOT NULL) OR
    (link_class = 'pc_only' AND source_event_id IS NOT NULL AND ib_trade_id IS NULL))
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
"""


def upgrade() -> None:
    op.execute(_DDL)


def downgrade() -> None:
    op.drop_table("pc_ib_links")
