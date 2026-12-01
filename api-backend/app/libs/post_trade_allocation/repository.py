"""Post-trade allocation repository: pure DB access for the daily contract documents.

No document building, no checking, no commits (flush only): the service owns the
transaction boundary.
"""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.post_trade_allocation import (
    CrmPostTradeAllocation,
    CrmPostTradeAllocationCheck,
)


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

    def insert_check(self, pta_id: int, status: str, errors: list[dict], warnings: list[dict]) -> None:
        self.db.add(
            CrmPostTradeAllocationCheck(
                pta_id=pta_id,
                checked_at=datetime.now(timezone.utc),
                status=status,
                errors=json.dumps(errors, ensure_ascii=False),
                warnings=json.dumps(warnings, ensure_ascii=False),
            )
        )
        self.db.flush()
