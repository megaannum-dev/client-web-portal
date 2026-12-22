"""Post-trade allocation service.

run() generates the CRM's daily `post_trade_allocation` contract document for every
trading day that has none yet. The GET path serves traded amounts from the stored documents.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core import flex_import, ib_ingest
from app.core.config import get_settings
from app.core.scheduler import active_window
from app.core.signing import SigningUnavailable, signing_available
from app.core.storage import Bucket, StoredFile, get_storage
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
_XML_HASH_CACHE: dict[tuple[str, int | None, float | None], str] = {}


def _xml_key(day: date) -> str:
    return f"trade-confirm/{day:%Y-%m}/ib_trades_{day:%Y%m%d}.xml"


def _xml_hash_for(info: StoredFile) -> tuple[str, Callable[[], bytes]]:
    storage = get_storage(Bucket.IB_FLEX)
    mtime_ts = info.modified_at.timestamp() if info.modified_at is not None else None
    cache_key = (info.key, info.size_bytes, mtime_ts)
    if info.size_bytes is not None and mtime_ts is not None and cache_key in _XML_HASH_CACHE:
        def _read_later() -> bytes:
            with storage.open(info.key) as handle:
                return handle.read()

        return _XML_HASH_CACHE[cache_key], _read_later

    with storage.open(info.key) as handle:
        raw = handle.read()
    digest = hashlib.sha256(raw).hexdigest()
    if info.size_bytes is not None and mtime_ts is not None:
        _XML_HASH_CACHE[cache_key] = digest
    return digest, lambda: raw


class PostTradeAllocationService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = PostTradeAllocationRepository(db)

    def run(self, *, now_et: datetime | None = None) -> list[tuple[date, int]]:
        """Sync archived IB Flex XML and generate PTA documents for the active window.

        Walks trading days in the configured lookback window (oldest first).
        Unchanged files whose sha256 matches `ib_flex_sync_state.xml_sha256`
        (and whose latest document was not rejected by PC) are a strict no-op.
        Changed files replace DB orders/trades/summaries and generate a new PTA
        version (unless content_key is unchanged and not rejected) atomically
        with updating `xml_sha256`.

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

        now = (now_et or datetime.now(_NY)).astimezone(_NY)
        lookback_period = getattr(settings, "pta_lookback_period", "month")
        after_market = getattr(settings, "ib_after_market", time(18, 0))
        anchor_raw = getattr(settings, "pta_anchor_date", None)
        anchor_override = (
            datetime.strptime(anchor_raw, "%Y%m%d").date() if anchor_raw else None
        )
        window = active_window(
            now, lookback_period, after_market, anchor_override=anchor_override
        )
        stat_by_key = {f.key: f for f in get_storage(Bucket.IB_FLEX).list("trade-confirm")}

        out: list[tuple[date, int]] = []
        for day in window:
            info = stat_by_key.get(_xml_key(day))
            if info is None:
                continue
            try:
                written = self._sync_one_date(day, info, fa_master, accounts, now)
            except SigningUnavailable:
                logger.warning("PTA: signing key went away; stopping, will retry next run")
                break
            if written is not None:
                out.append((day, written))
        return out

    # --- run() helpers -------------------------------------------------------

    def _sync_one_date(
        self,
        day: date,
        info: StoredFile,
        fa_master: str,
        accounts: set[str],
        now_et: datetime,
    ) -> int | None:
        """One date, one transaction. Returns the new PTA version, or None when
        nothing new was written (no-op, invalid XML, or whitespace-only edit).
        """
        disk_sha256, read_raw = _xml_hash_for(info)
        state = self.repo.get_sync_state(day)
        latest = self.repo.latest_document(day)
        latest_status = self.repo.latest_pc_status(latest.id) if latest else None
        last_rejected = latest_status is not None and latest_status.status == "rejected"

        if (
            state is not None
            and state.xml_sha256 == disk_sha256
            and latest is not None
            and not last_rejected
        ):
            return None
        if state is not None and state.failed_sha256 == disk_sha256:
            return None

        raw = read_raw()
        disk_sha256 = hashlib.sha256(raw).hexdigest()
        try:
            file_type, orders, trades, summaries = ib_ingest.validate_trade_payload(
                day, raw, now_et=None
            )
        except (ib_ingest.IngestFailed, ValueError) as exc:
            logger.error("PTA: invalid XML for %s (%s); keeping prior state", day, exc)
            self.repo.upsert_sync_state(day, failed_sha256=disk_sha256)
            self.db.commit()
            return None

        try:
            with self.db.begin_nested():
                flex_import.replace_day(
                    day, orders, trades, summaries, conn=self.db.connection()
                )
                version = self._generate(
                    day,
                    trades,
                    fa_master,
                    accounts,
                    file_type=file_type,
                    force_reemit=last_rejected,
                    now_et=now_et,
                )
                self.repo.upsert_sync_state(day, xml_sha256=disk_sha256, failed_sha256=None)
            self.db.commit()
            return version
        except SigningUnavailable:
            self.db.rollback()
            raise
        except Exception:
            self.db.rollback()
            logger.exception("PTA: document generation failed for %s", day)
            raise

    def _generate(
        self,
        day: date,
        rows: list[dict],
        fa_master: str,
        accounts: set[str],
        *,
        file_type: str = "TCF",
        force_reemit: bool = False,
        now_et: datetime | None = None,
    ) -> int | None:
        latest = self.repo.latest_document(day)
        previous = json.loads(latest.document) if latest else None
        accepted = self.repo.latest_accepted_document(day)
        supersedes_id = (
            json.loads(accepted.document)["report_id"]
            if accepted
            else (previous["report_id"] if previous else None)
        )
        ib_report_kind = "flex_activity" if file_type == "AF" else "flex_trade_confirmation"
        doc = document.build(
            rows,
            trade_date=day,
            fa_master=fa_master,
            previous=previous,
            ib_report_kind=ib_report_kind,
            supersedes_report_id=supersedes_id,
        )
        if previous and document.content_key(doc) == document.content_key(previous) and not force_reemit:
            return None  # same statement content: nothing new to write

        self.repo.insert_document(day, doc["version"], json.dumps(doc, ensure_ascii=False))
        if force_reemit:
            logger.warning(
                "PTA %s v%s regenerated after PC rejection (supersedes=%s)",
                day,
                doc["version"],
                supersedes_id,
            )
        # The checker only alerts (log line); it never blocks the insert and stores nothing.
        try:
            today = (now_et or datetime.now(_NY)).astimezone(_NY).date()
            ctx = Context(fa_master, accounts, US_HOLIDAYS, today=today, previous=previous)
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
