"""Post-trade allocation service.

run() generates the CRM's daily `post_trade_allocation` contract document for every
trading day that has none yet. The GET path serves mock money data (mock_money.py).
"""

from __future__ import annotations

import json
import logging
from collections import Counter
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.flex_query import FlexUnavailable, StoredFetcher
from app.core.ib_ingest import archived_days
from app.libs.mock_money import mock_pta_history, mock_pta_runs, mock_pta_view
from app.libs.post_trade_allocation import document
from app.libs.post_trade_allocation.contract import (
    US_HOLIDAYS,
    Context,
    check_issues,
    status_of,
)
from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository
from app.schemas.post_trade_allocation import (
    PostTradeAllocationView,
    PtaHistoryOut,
    PtaRunListOut,
)

logger = logging.getLogger(__name__)

_NY = ZoneInfo("America/New_York")


class PostTradeAllocationService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = PostTradeAllocationRepository(db)

    def run(self) -> list[tuple[date, int]]:
        """Generate a document for every trading day that has none, oldest first.

        Pending = weekdays in [floor, anchor], not US holidays, with no document
        yet. Floor is the earliest stored document, or the anchor itself on a
        first run (one date, not all of history). A day whose statement is not
        archived yet stays pending and is retried next run.

        Returns [(trade_date, version)] for the documents written.
        """
        settings = get_settings()
        if len(settings.ib_accounts) != 1:
            raise RuntimeError(
                f"PTA needs exactly one FA master in settings.ib_accounts, got {sorted(settings.ib_accounts)}"
            )
        fa_master, sub_accounts = next(iter(settings.ib_accounts.items()))
        accounts = set(sub_accounts)

        anchor = self._resolve_anchor()
        if anchor is None:
            # No source data at all -- a fresh install, not an error.
            logger.info("PTA: no archived IB statements; nothing to generate")
            return []

        out: list[tuple[date, int]] = []
        for day in self._pending_dates(anchor):
            written = self._run_one_date(day, fa_master, accounts)
            if written is not None:
                out.append((day, written))
        return out

    # --- run() helpers -------------------------------------------------------

    def _resolve_anchor(self) -> str | None:
        """Newest trading day the scan may reach, as YYYYMMDD.

        PTA_ANCHOR_DATE when set, else the newest day the IB flex archive holds
        a statement for -- so generation never runs ahead of its source. An
        EMPTY statement counts: it is positive evidence nothing traded.
        Returns None when neither is available (archived_days() is [] and a
        bare max([]) would raise).

        Read ONCE per run() and passed down, so a statement landing mid-scan
        cannot move the target.
        """
        configured = get_settings().pta_anchor_date
        if configured:
            return configured
        days = archived_days()
        return max(days).strftime("%Y%m%d") if days else None

    def _pending_dates(self, anchor: str) -> list[date]:
        """Trading days (weekday, not a US holiday) in [floor, anchor] with no document."""
        last = datetime.strptime(anchor, "%Y%m%d").date()
        floor = self.repo.earliest_document_date() or last
        if floor > last:
            return []
        have = self.repo.document_dates(floor, last)
        out = []
        day = floor
        while day <= last:
            if day.weekday() < 5 and day not in US_HOLIDAYS and day not in have:
                out.append(day)
            day += timedelta(days=1)
        return out

    def _run_one_date(self, day: date, fa_master: str, accounts: set[str]) -> int | None:
        """One date, one transaction. Returns the new version, or None when
        nothing was written (statement unavailable, or content unchanged).

        One bad date must not undo the dates already generated earlier in this
        same scan, hence per-date commits.
        """
        try:
            rows = StoredFetcher().fetch(day).fills
        except FlexUnavailable:
            logger.warning("PTA: no stored IB statement for %s; will retry next run", day)
            return None
        try:
            with self.db.begin_nested():
                version = self._generate(day, rows, fa_master, accounts)
            self.db.commit()
            return version
        except Exception:
            self.db.rollback()
            logger.exception("PTA: document generation failed for %s", day)
            raise

    def _generate(self, day: date, rows: list[dict], fa_master: str, accounts: set[str]) -> int | None:
        latest = self.repo.latest_document(day)
        previous = json.loads(latest.document) if latest else None
        doc = document.build(rows, trade_date=day, fa_master=fa_master, previous=previous)
        if previous and document.content_key(doc) == document.content_key(previous):
            return None  # same statement content: nothing new to write

        row = self.repo.insert_document(day, doc["version"], json.dumps(doc, ensure_ascii=False))
        # The checker records a verdict; it never blocks the insert.
        try:
            with self.db.begin_nested():
                ctx = Context(
                    fa_master, accounts, US_HOLIDAYS, today=datetime.now(_NY).date(), previous=previous
                )
                errors, warnings = check_issues(doc, ctx, signed=False)
                status = status_of(errors, warnings)
                self.repo.insert_check(
                    row.id, status, [e.as_dict() for e in errors], [w.as_dict() for w in warnings]
                )
            warn_counts = Counter(w.code for w in warnings)
            logger.log(
                logging.ERROR if status == "rejected" else logging.INFO,
                "PTA %s v%s check=%s errors=%s warnings=%s",
                day,
                doc["version"],
                status,
                [e.code for e in errors],
                [f"{c}x{n}" for c, n in warn_counts.items()],
            )
        except Exception:
            logger.exception("PTA %s v%s: checker failed; document kept without a check row", day, doc["version"])
        return doc["version"]

    # --- GET path: mock money data (see app/libs/mock_money.py) ---------------
    def get_view(self, trade_date: str | None = None) -> PostTradeAllocationView | None:
        """GET /post-trade-allocation?date=. No date -> newest mock run day."""
        if trade_date is None:
            return mock_pta_view(date.fromisoformat(self.list_runs().runs[0].date))
        try:
            return mock_pta_view(datetime.strptime(trade_date.replace("-", ""), "%Y%m%d").date())
        except ValueError:
            return None  # router renders its empty view

    def list_runs(self, include_empty: bool = False) -> PtaRunListOut:
        """GET /post-trade-allocation/runs — feeds the DateControl dropdown."""
        return mock_pta_runs(datetime.now(_NY).date(), include_empty)

    def get_history(
        self, from_date: str, to_date: str, model_id: str | None = None
    ) -> PtaHistoryOut:
        # ponytail: model_id is accepted for wire parity; the mock series is all-models.
        return mock_pta_history(date.fromisoformat(from_date), date.fromisoformat(to_date))


def _format_date(trade_date: str) -> str:
    """YYYYMMDD -> YYYY-MM-DD wire format (D-6)."""
    return f"{trade_date[0:4]}-{trade_date[4:6]}-{trade_date[6:8]}"
