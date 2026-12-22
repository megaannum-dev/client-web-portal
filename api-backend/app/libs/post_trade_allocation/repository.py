"""Post-trade allocation repository: pure DB access for the daily contract documents.

No document building, no checking, no commits (flush only): the service owns the
transaction boundary.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from typing import Any

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.crm_records import PcRecordStatus
from app.models.ib_flex_sync import IbFlexSyncState
from app.models.post_trade_allocation import CrmPostTradeAllocation

ACCEPTED_PC_STATUSES = ("accepted", "accepted_with_warnings")
_UNSET = object()


class PostTradeAllocationRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def earliest_document_date(self) -> date | None:
        """MIN(trade_date) over every stored document -- the scan floor."""
        return self.db.query(func.min(CrmPostTradeAllocation.trade_date)).scalar()

    def document_dates(self, start: date, end: date) -> set[date]:
        """Trade dates in [start, end] that already have at least one document."""
        rows = (
            self.db.query(CrmPostTradeAllocation.trade_date)
            .filter(CrmPostTradeAllocation.trade_date.between(start, end))
            .distinct()
            .all()
        )
        return {r[0] for r in rows}

    def latest_document(self, day: date) -> CrmPostTradeAllocation | None:
        """The highest-version document for one trade date."""
        return (
            self.db.query(CrmPostTradeAllocation)
            .filter(CrmPostTradeAllocation.trade_date == day)
            .order_by(CrmPostTradeAllocation.version.desc())
            .first()
        )

    def newest_document_date(self) -> date | None:
        """MAX(trade_date) over every stored document."""
        return self.db.query(func.max(CrmPostTradeAllocation.trade_date)).scalar()

    def latest_documents(self, start: date, end: date) -> list[CrmPostTradeAllocation]:
        """Highest-version document per trade date in [start, end], oldest date first."""
        newest = (
            self.db.query(
                CrmPostTradeAllocation.trade_date.label("trade_date"),
                func.max(CrmPostTradeAllocation.version).label("version"),
            )
            .filter(CrmPostTradeAllocation.trade_date.between(start, end))
            .group_by(CrmPostTradeAllocation.trade_date)
            .subquery()
        )
        return (
            self.db.query(CrmPostTradeAllocation)
            .join(
                newest,
                (CrmPostTradeAllocation.trade_date == newest.c.trade_date)
                & (CrmPostTradeAllocation.version == newest.c.version),
            )
            .order_by(CrmPostTradeAllocation.trade_date)
            .all()
        )

    def insert_document(self, day: date, version: int, text: str) -> CrmPostTradeAllocation:
        row = CrmPostTradeAllocation(trade_date=day, version=version, document=text)
        self.db.add(row)
        self.db.flush()
        return row

    def latest_accepted_document(self, day: date) -> CrmPostTradeAllocation | None:
        """Highest-version document for `day` accepted by PC (with or without warnings)."""
        return (
            self.db.query(CrmPostTradeAllocation)
            .join(
                PcRecordStatus,
                (PcRecordStatus.crm_table == "crm_post_trade_allocations")
                & (PcRecordStatus.row_id == CrmPostTradeAllocation.id)
                & (PcRecordStatus.status.in_(ACCEPTED_PC_STATUSES)),
            )
            .filter(CrmPostTradeAllocation.trade_date == day)
            .order_by(CrmPostTradeAllocation.version.desc())
            .first()
        )

    def latest_pc_status(self, row_id: int) -> PcRecordStatus | None:
        """PC's check status row for one `crm_post_trade_allocations` row id."""
        return (
            self.db.query(PcRecordStatus)
            .filter(
                PcRecordStatus.crm_table == "crm_post_trade_allocations",
                PcRecordStatus.row_id == row_id,
            )
            .first()
        )

    def get_sync_state(self, day: date) -> IbFlexSyncState | None:
        """Sync state row for one trade date, or None if never synced."""
        return (
            self.db.query(IbFlexSyncState)
            .filter(IbFlexSyncState.trade_date == day)
            .first()
        )

    def upsert_sync_state(
        self,
        day: date,
        *,
        xml_sha256: Any = _UNSET,
        failed_sha256: Any = _UNSET,
        validated_at: Any = _UNSET,
    ) -> IbFlexSyncState:
        """Create or update `ib_flex_sync_state` for `day`, touching only passed fields."""
        row = self.get_sync_state(day)
        if row is None:
            row = IbFlexSyncState(trade_date=day)
            self.db.add(row)
        sha_updated = False
        if xml_sha256 is not _UNSET:
            row.xml_sha256 = xml_sha256
            sha_updated = True
        if failed_sha256 is not _UNSET:
            row.failed_sha256 = failed_sha256
            sha_updated = True
        if validated_at is not _UNSET:
            row.validated_at = validated_at
        if sha_updated:
            row.synced_at = datetime.now(timezone.utc).replace(tzinfo=None)
        self.db.flush()
        return row
