"""Allocation matrix repositories — split from app/libs/pc/repository.py (007-A).

AllocationRepository and MatrixReadRepository. Pure DB access, no business logic.
"""

from __future__ import annotations

import json
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.libs.trade_models.repository import _SubscriptionCell, _WatermarkResult
from app.models.pm import (
    AllocationModelSnapshot,
    AllocationPeriod,
    AllocationPeriodModel,
    PeriodStatus,
)

# Exported alias — allocation_matrix code uses AllocationCellRow throughout.
AllocationCellRow = _SubscriptionCell


def parse_book_capital(raw: Any) -> dict[str, int] | None:
    """Parse stored JSON book_capital into {book: whole_dollar_int}, or None."""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8")
        except UnicodeDecodeError:
            return None
    if isinstance(raw, str):
        stripped = raw.strip()
        if not stripped:
            return None
        try:
            raw = json.loads(stripped)
        except json.JSONDecodeError:
            return None
    if not isinstance(raw, dict):
        return None
    parsed: dict[str, int] = {}
    for k, v in raw.items():
        if isinstance(v, bool):
            return None
        if isinstance(v, int):
            parsed[str(k).strip().lower()] = v
        elif isinstance(v, (float, Decimal)) and v == int(v):
            parsed[str(k).strip().lower()] = int(v)
        elif isinstance(v, str):
            try:
                parsed[str(k).strip().lower()] = int(v.strip())
            except ValueError:
                return None
        else:
            return None
    return parsed


# ---------------------------------------------------------------------------
# AllocationRepository
# ---------------------------------------------------------------------------


class AllocationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def list_periods(self) -> list[AllocationPeriod]:
        return (
            self.db.query(AllocationPeriod)
            .order_by(AllocationPeriod.created_at.desc())
            .all()
        )

    def get_period(self, period_id: uuid.UUID) -> AllocationPeriod | None:
        return (
            self.db.query(AllocationPeriod)
            .filter(AllocationPeriod.id == period_id)
            .one_or_none()
        )

    def get_open_period(self) -> AllocationPeriod | None:
        return (
            self.db.query(AllocationPeriod)
            .filter(AllocationPeriod.status == PeriodStatus.OPEN)
            .one_or_none()
        )

    def create_period(self, label: str) -> AllocationPeriod:
        period = AllocationPeriod(
            id=uuid.uuid4(),
            label=label,
            status=PeriodStatus.OPEN,
        )
        self.db.add(period)
        self.db.flush()
        return period

    def confirm_period(
        self, period_id: uuid.UUID, actor: str, confirmed_at: datetime
    ) -> AllocationPeriod | None:
        period = self.get_period(period_id)
        if period is None:
            return None
        period.status = PeriodStatus.CONFIRMED
        period.confirmed_by = actor
        period.confirmed_at = confirmed_at
        self.db.flush()
        return period

    def write_snapshots(
        self, period_id: uuid.UUID, rows: list[dict]
    ) -> None:
        """Insert one AllocationModelSnapshot row per cell dict."""
        snaps = [
            AllocationModelSnapshot(
                period_id=period_id,
                user_id=row["user_id"],
                model_id=row["model_id"],
                multiplier=row["multiplier"],
                ib_account=row.get("ib_account"),
                book_capital=row.get("book_capital"),
            )
            for row in rows
        ]
        self.db.add_all(snaps)
        self.db.flush()

    def write_period_models(
        self, period_id: uuid.UUID, models: list[dict]
    ) -> None:
        """Insert one AllocationPeriodModel row per distinct model referenced this period.

        Freezes model_name/model_size at confirm time (DB B-4) so a later rename
        or resize of the live model does not retroactively change a confirmed view.
        """
        rows = [
            AllocationPeriodModel(
                period_id=period_id,
                model_id=m["model_id"],
                model_name=m["model_name"],
                model_size=m["model_size"],
            )
            for m in models
        ]
        self.db.add_all(rows)
        self.db.flush()

    def find_by_label(self, label: str) -> AllocationPeriod | None:
        return (
            self.db.query(AllocationPeriod)
            .filter(AllocationPeriod.label == label)
            .one_or_none()
        )

    def read_snapshots(self, period_id: uuid.UUID) -> list[AllocationModelSnapshot]:
        return (
            self.db.query(AllocationModelSnapshot)
            .filter(AllocationModelSnapshot.period_id == period_id)
            .all()
        )

    def read_period_models(self, period_id: uuid.UUID) -> list[AllocationPeriodModel]:
        return (
            self.db.query(AllocationPeriodModel)
            .filter(AllocationPeriodModel.period_id == period_id)
            .all()
        )

    def get_latest_confirmed_period(self) -> AllocationPeriod | None:
        return (
            self.db.query(AllocationPeriod)
            .filter(AllocationPeriod.status == PeriodStatus.CONFIRMED)
            .order_by(
                AllocationPeriod.confirmed_at.desc(),
                AllocationPeriod.created_at.desc(),
            )
            .first()
        )

    def read_latest_confirmed_book_capital(
        self,
    ) -> dict[tuple[uuid.UUID, uuid.UUID], dict[str, int]]:
        latest = self.get_latest_confirmed_period()
        if latest is None:
            return {}
        snaps = (
            self.db.query(AllocationModelSnapshot)
            .filter(
                AllocationModelSnapshot.period_id == latest.id,
                AllocationModelSnapshot.book_capital.isnot(None),
            )
            .all()
        )
        out: dict[tuple[uuid.UUID, uuid.UUID], dict[str, int]] = {}
        for snap in snaps:
            parsed = parse_book_capital(snap.book_capital)
            if parsed is not None:
                out[(snap.user_id, snap.model_id)] = parsed
        return out


# ---------------------------------------------------------------------------
# MatrixReadRepository (stub — future read-path optimisations)
# ---------------------------------------------------------------------------


class MatrixReadRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def cell_and_roster_stream(self) -> list:
        """
        UNION ALL: subscription cells (LIVE models only) + client roster.
        Returns raw Row objects with fields:
          row_kind, user_id, model_id, multiplier, model_size, book, client_ib,
          name, email

        The cell branch LEFT JOINs every client_ib_accounts row for that
        client and model (books dt, pt, inb — not only dt). One subscription
        can therefore emit several rows that share the same multiplier.
        _build_matrix keeps units as that single multiplier and collects the
        book rows. The roster branch has no model, so book and client_ib
        are NULL.
        """
        sql = text("""
            SELECT 'cell'   AS row_kind,
                   cs.user_id, cs.model_id, cs.multiplier, m.model_size,
                   cia.book AS book,
                   cia.ib_account AS client_ib, NULL AS name, NULL AS email
              FROM client_subscriptions cs
              JOIN models          m  ON m.id = cs.model_id AND m.status = 'live'
              LEFT JOIN client_ib_accounts cia
                     ON cia.user_id = cs.user_id AND cia.model_id = cs.model_id
            UNION ALL
            SELECT 'client' AS row_kind,
                   u.id     AS user_id, NULL AS model_id, NULL AS multiplier,
                   NULL     AS model_size, NULL AS book, NULL AS client_ib,
                   cp.name, u.email
              FROM users u
              JOIN client_profiles cp ON cp.user_id = u.id
             WHERE u.portal = 'client'
        """)
        return self.db.execute(sql).fetchall()

    def live_models_with_aggregates(self) -> list:
        """
        LIVE models with pre-aggregated col_units / col_fund.
        Returns raw Row objects with fields:
          id, name, model_size, master_ib, required_books, col_units, col_fund

        required_books is the model's book list (dt, pt, inb). The aggregate
        does not join client_ib_accounts, so column units stay one sum of
        subscription multipliers.
        """
        sql = text("""
            SELECT m.id, m.name, m.model_size,
                   m.master_ib_account AS master_ib,
                   m.required_books AS required_books,
                   COALESCE(SUM(cs.multiplier), 0)                AS col_units,
                   COALESCE(SUM(cs.multiplier * m.model_size), 0) AS col_fund
              FROM models m
              LEFT JOIN client_subscriptions cs ON cs.model_id = m.id
             WHERE m.status = 'live'
             GROUP BY m.id, m.name, m.model_size, m.master_ib_account, m.required_books
        """)
        return self.db.execute(sql).fetchall()

    def combined_watermarks(self) -> dict:
        """
        Four (max_updated_at, count) probes in one round-trip.
        Returns dict with keys: subs, models, clients, accounts — each a _WatermarkResult.

        `accounts` is client_ib_accounts. A reassign does not touch the
        subscription or the snapshot, so the open ETag and the confirmed
        cache key both have to see it.
        """
        sql = text("""
            SELECT
              (SELECT MAX(updated_at) FROM client_subscriptions) AS subs_max,
              (SELECT COUNT(*)        FROM client_subscriptions) AS subs_cnt,
              (SELECT MAX(updated_at) FROM models WHERE status = 'live') AS models_max,
              (SELECT COUNT(*)        FROM models WHERE status = 'live') AS models_cnt,
              (SELECT MAX(updated_at) FROM client_profiles)      AS clients_max,
              (SELECT COUNT(*)        FROM client_profiles)      AS clients_cnt,
              (SELECT MAX(updated_at) FROM client_ib_accounts)   AS accounts_max,
              (SELECT COUNT(*)        FROM client_ib_accounts)   AS accounts_cnt,
              (SELECT MAX(confirmed_at) FROM allocation_periods WHERE status = 'confirmed') AS conf_max,
              (SELECT COUNT(*)          FROM allocation_periods WHERE status = 'confirmed') AS conf_cnt
        """)
        row = self.db.execute(sql).one()
        return {
            "subs":      _WatermarkResult(row.subs_max,     row.subs_cnt     or 0),
            "models":    _WatermarkResult(row.models_max,   row.models_cnt   or 0),
            "clients":   _WatermarkResult(row.clients_max,  row.clients_cnt  or 0),
            "accounts":  _WatermarkResult(row.accounts_max, row.accounts_cnt or 0),
            "confirmed": _WatermarkResult(row.conf_max,     row.conf_cnt     or 0),
        }
