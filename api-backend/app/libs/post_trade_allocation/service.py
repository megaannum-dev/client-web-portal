"""Post-trade allocation service.

run() generates the CRM's daily `post_trade_allocation` contract document for every
trading day that has none yet. The GET path serves traded amounts from the stored documents.
"""

from __future__ import annotations

import json
import logging
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.flex_query import FlexUnavailable, StoredFetcher
from app.core.ib_ingest import archived_days
from app.core.signing import SigningUnavailable, signing_available
from app.libs.client_ib_accounts import owner_by_account
from app.libs.post_trade_allocation import document
from app.libs.post_trade_allocation.contract import (
    US_HOLIDAYS,
    Context,
    check_issues,
    status_of,
)
from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository
from app.models.pm import ClientSubscription, Model
from app.models.users import ClientProfile, User
from app.schemas.post_trade_allocation import (
    PostTradeAllocationView,
    PtaClientShareOut,
    PtaHistoryEntryOut,
    PtaHistoryOut,
    PtaModelOut,
    PtaRunListEntryOut,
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
        if not signing_available():
            logger.warning("PTA: no signing key; nothing written, will retry next run")
            return []

        anchor = self._resolve_anchor()
        if anchor is None:
            # No source data at all -- a fresh install, not an error.
            logger.info("PTA: no archived IB statements; nothing to generate")
            return []

        out: list[tuple[date, int]] = []
        for day in self._pending_dates(anchor):
            try:
                written = self._run_one_date(day, fa_master, accounts)
            except SigningUnavailable:
                logger.warning("PTA: signing key went away; stopping, will retry next run")
                break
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
        except SigningUnavailable:
            self.db.rollback()
            raise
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

        self.repo.insert_document(day, doc["version"], json.dumps(doc, ensure_ascii=False))
        # The checker only alerts (log line); it never blocks the insert and stores nothing.
        try:
            ctx = Context(fa_master, accounts, US_HOLIDAYS, today=datetime.now(_NY).date(), previous=previous)
            errors, warnings = check_issues(doc, ctx, signed=True)
            status = status_of(errors, warnings)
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
            logger.exception("PTA %s v%s: checker failed; document kept", day, doc["version"])
        return doc["version"]

    # --- GET path: read the stored documents ---------------------------------
    def get_view(self, trade_date: str | None = None) -> PostTradeAllocationView | None:
        """GET /post-trade-allocation?date=. No date -> newest documented day."""
        if trade_date is None:
            day = self.repo.newest_document_date()
        else:
            try:
                day = datetime.strptime(trade_date.replace("-", ""), "%Y%m%d").date()
            except ValueError:
                return None  # router renders its empty view
        row = self.repo.latest_document(day) if day else None
        if row is None:
            return None
        by_model = self._by_model(row, owner_by_account(self.db))
        real = {UUID(k) for k in by_model if k != _UNASSIGNED}
        models = {m.id: m for m in self.db.query(Model).filter(Model.id.in_(real))} if real else {}
        names = self._client_names({uid for accts in by_model.values() for uid, _ in accts if uid})
        units = {
            (s.user_id, s.model_id): s.multiplier
            for s in self.db.query(ClientSubscription).filter(ClientSubscription.model_id.in_(real))
        } if real else {}

        out: list[PtaModelOut] = []
        for key, accts in by_model.items():
            traded = sum(accts.values(), ZERO)
            if key == _UNASSIGNED:
                out.append(PtaModelOut(id=key, name="Unassigned", acct="", traded=float(traded),
                                       unitsTotal=0, clientShares=[]))
                continue
            per_client: dict[UUID, Decimal] = defaultdict(lambda: ZERO)
            for (uid, _), amount in accts.items():
                per_client[uid] += amount
            shares = [
                PtaClientShareOut(
                    clientId=str(uid),
                    name=names.get(uid, str(uid)),
                    units=float(units.get((uid, UUID(key)), ZERO)),
                    allocated=float(allocated),
                    pct=int((allocated / traded * 100).quantize(Decimal("1"), ROUND_HALF_UP)) if traded else 0,
                )
                for uid, allocated in per_client.items()
            ]
            shares.sort(key=lambda c: c.name)
            m = models[UUID(key)]
            out.append(PtaModelOut(id=key, name=m.name, acct=m.master_ib_account or "", traded=float(traded),
                                   unitsTotal=sum(s.units for s in shares), clientShares=shares))
        out.sort(key=lambda m: m.name)
        return PostTradeAllocationView(
            tradeDate=day.isoformat(),
            grandTotal=float(sum((Decimal(str(m.traded)) for m in out), ZERO)),
            models=out,
        )

    def list_runs(self, include_empty: bool = False) -> PtaRunListOut:
        """GET /post-trade-allocation/runs — feeds the DateControl dropdown."""
        first, last = self.repo.earliest_document_date(), self.repo.newest_document_date()
        if first is None:
            return PtaRunListOut(runs=[])
        owners = owner_by_account(self.db)
        rows = self.repo.latest_documents(first, last)
        runs = [
            PtaRunListEntryOut(date=r.trade_date.isoformat(), grandTotal=float(_total(self._by_model(r, owners))))
            for r in reversed(rows)
            if include_empty or json.loads(r.document).get("fill_count")
        ]
        return PtaRunListOut(runs=runs)

    def get_history(
        self, from_date: date, to_date: date, model_id: str | None = None
    ) -> PtaHistoryOut:
        owners = owner_by_account(self.db)
        series = []
        for r in self.repo.latest_documents(from_date, to_date):
            by_model = self._by_model(r, owners)
            keys = by_model if model_id is None else [model_id]
            pnl = sum((sum(by_model.get(k, {}).values(), ZERO) for k in keys), ZERO)
            series.append(PtaHistoryEntryOut(date=r.trade_date.isoformat(), pnl=float(pnl)))
        return PtaHistoryOut(series=series)

    # --- GET helpers ---------------------------------------------------------

    def _by_model(self, row, owners) -> dict[str, dict[tuple[UUID | None, str], Decimal]]:
        """One document -> {model key: {(user_id, account): signed proceeds}}.

        Only execution lines count; SELL is +, BUY is -; commission excluded.
        Accounts nobody owns land under the synthetic "unassigned" model.
        """
        # ponytail: all USD assumed; split by instrument.currency when non-USD trades appear.
        out: dict[str, dict[tuple[UUID | None, str], Decimal]] = {}
        for f in json.loads(row.document).get("fills", []):
            inst = f.get("instrument") or {}
            qty, price, mult = f.get("quantity"), f.get("price"), inst.get("multiplier")
            if f.get("line_type") != "execution" or None in (qty, price, mult):
                continue
            sign = 1 if f.get("side") == "SELL" else -1
            amount = sign * Decimal(str(qty)) * Decimal(str(price)) * Decimal(str(mult))
            account = f.get("ib_account") or ""
            owner = owners.get(account)
            key, uid = (str(owner[1]), owner[0]) if owner else (_UNASSIGNED, None)
            cell = out.setdefault(key, {})
            cell[(uid, account)] = cell.get((uid, account), ZERO) + amount
        return out

    def _client_names(self, user_ids: set[UUID]) -> dict[UUID, str]:
        """ClientProfile.name, else email, else the id."""
        if not user_ids:
            return {}
        rows = (
            self.db.query(User.id, User.email, ClientProfile.name)
            .outerjoin(ClientProfile, ClientProfile.user_id == User.id)
            .filter(User.id.in_(user_ids))
            .all()
        )
        return {uid: (name or email or str(uid)) for uid, email, name in rows}


_UNASSIGNED = "unassigned"
ZERO = Decimal("0")


def _total(by_model: dict) -> Decimal:
    return sum((sum(a.values(), ZERO) for a in by_model.values()), ZERO)


def _format_date(trade_date: str) -> str:
    """YYYYMMDD -> YYYY-MM-DD wire format (D-6)."""
    return f"{trade_date[0:4]}-{trade_date[4:6]}-{trade_date[6:8]}"
