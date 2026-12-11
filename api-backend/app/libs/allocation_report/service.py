"""Allocation report service.

build_draft() assembles the day's `allocation_report` body from the archived Activity Flex statement
(previous trading day) plus DB data and self-checks it. approve() rebuilds, signs and inserts it into
crm_allocation_snapshots. Nothing is stored before approval: the draft is recomputed on every read.
"""

from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crm_contract import US_HOLIDAYS
from app.core.flex_activity import archived_activity_days, load_activity
from app.core.flex_query import FlexUnavailable
from app.core.signing import SigningUnavailable, body_sha256, sign
from app.libs.allocation_report.capital import split_capital
from app.libs.allocation_report.contract import PC_MODELS, Context, Issue, check_issues
from app.libs.allocation_report.repository import AllocationReportRepository
from app.libs.allocation_report.schemas import DraftOut, HistoryOut, PcStatusOut, SnapshotViewOut
from app.libs.client_ib_accounts import BOOKS
from app.models.onboarding import AllotRdmpKind, AllotRdmpStatus
from app.models.users import User

_NY = ZoneInfo("America/New_York")
_HKT = ZoneInfo("Asia/Hong_Kong")
SNAPSHOT_DEADLINE_HKT = time(17, 0)
_STAFF_ID = re.compile(r"^[A-Za-z0-9._-]{2,40}$")
_REDEEMING = (AllotRdmpStatus.AWAITING_PM, AllotRdmpStatus.AWAITING_CO, AllotRdmpStatus.APPROVED)
# Preview-only envelope values; an issue about these says nothing about the draft.
_PLACEHOLDER_PATHS = frozenset(
    f"document.{k}" for k in ("report_id", "sequence", "as_of", "prepared_by", "approved_by")
)
_US_HOLIDAY_STRS = sorted(d.isoformat() for d in US_HOLIDAYS)


def _is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in US_HOLIDAYS


def _today_hkt() -> date:
    return datetime.now(_HKT).date()


def previous_trading_day(day: date) -> date:
    day -= timedelta(days=1)
    while not _is_trading_day(day):
        day -= timedelta(days=1)
    return day


def next_trading_day(day: date) -> date:
    day += timedelta(days=1)
    while not _is_trading_day(day):
        day += timedelta(days=1)
    return day


@dataclass
class Draft:
    trade_date: date | None
    source_day: date | None
    activity_missing: bool
    content: dict | None = None
    digest: str | None = None
    errors: list[Issue] = field(default_factory=list)
    warnings: list[Issue] = field(default_factory=list)
    own_errors: list[Issue] = field(default_factory=list)  # found while building, not by the contract checker
    ctx: Context | None = None
    next_sequence: int = 1
    non_trading_day: date | None = None


def _fa_master() -> str:
    masters = get_settings().ib_accounts
    if len(masters) != 1:
        raise RuntimeError(f"allocation report needs exactly one FA master in settings.ib_accounts, got {sorted(masters)}")
    return next(iter(masters))


class AllocationReportService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AllocationReportRepository(db)

    # --- draft ---------------------------------------------------------------

    def build_draft(self, trade_date: date | None = None) -> Draft:
        if trade_date is None:
            today = _today_hkt()
            if not _is_trading_day(today):
                return Draft(None, None, False, non_trading_day=today)
            trade_date = today
        source_day = previous_trading_day(trade_date)
        try:
            facts = load_activity(source_day)
        except FlexUnavailable:
            return Draft(trade_date, source_day, True)

        fa_master = _fa_master()
        own: list[Issue] = []
        if facts.fa_master != fa_master:
            own.append(Issue("master.activity_mismatch", "document.fa_master", "the activity statement is for another master account"))
        latest = self.repo.latest_snapshot()
        previous = json.loads(latest.document) if latest else None
        models, accounts, missing = self._rows(trade_date, facts, previous, own)
        content = {
            "schema_version": "1.0",
            "report_type": "allocation_report",
            "trade_date": trade_date.isoformat(),
            "fa_master": fa_master,
            "models": models,
            "accounts": accounts,
        }
        own += [
            Issue("account.not_in_ib", f"document.accounts[{i}].account_value_usd", "not in the activity statement; value taken as 0")
            for i, a in enumerate(accounts)
            if a["ib_account"] in missing
        ]
        ctx = Context(fa_master, {a.ib_account for a in facts.accounts}, today=datetime.now(_NY).date(), previous=previous)
        next_sequence = latest.sequence + 1 if latest else 1
        preview = {
            **content,
            "report_id": str(uuid.uuid4()),
            "sequence": next_sequence,
            "as_of": datetime.now(_HKT).isoformat(timespec="seconds"),
            "prepared_by": "crm",
            "approved_by": "pending-approver",
        }
        preview["integrity"] = {"body_sha256": body_sha256(preview)}
        errors, warnings = check_issues(preview, ctx, signed=False)
        own = list(dict.fromkeys(own))
        return Draft(
            trade_date, source_day, False, content, body_sha256(content),
            errors=own + [e for e in errors if e.path not in _PLACEHOLDER_PATHS],
            warnings=[w for w in warnings if w.path not in _PLACEHOLDER_PATHS],
            own_errors=own, ctx=ctx, next_sequence=next_sequence,
        )

    def _rows(self, trade_date: date, facts, previous: dict | None, own: list[Issue]):
        """(models, accounts, ib accounts missing from the statement). Issues found on the way go to `own`."""
        subs = self.repo.live_subscriptions()
        user_ids = {s.user_id for s, _ in subs}
        by_sub = defaultdict(list)
        for a in self.repo.assigned_accounts():
            by_sub[(a.user_id, a.model_id)].append(a)
        refs = self.repo.client_refs(user_ids)
        mandate_ok = self.repo.mandate_ok_users(user_ids)
        events = defaultdict(list)
        for e in self.repo.allotments_redemptions(user_ids):
            events[(e.user_id, e.model_id)].append(e)
        prev_accounts = {a["ib_account"] for a in previous["accounts"]} if previous else set()
        in_ib = {a.ib_account: a for a in facts.accounts}

        accounts, missing = [], set()
        for sub, model in subs:
            if not model.code:
                own.append(Issue("model.no_code", "draft.models", "a live model with subscribers has no model code"))
                continue
            if model.model_size is None:
                own.append(Issue("model.no_size", "draft.models", "a live model with subscribers has no size"))
                continue
            ibs = [a.ib_account for a in sorted(by_sub[(sub.user_id, sub.model_id)], key=lambda a: BOOKS.index(a.book))]
            if not ibs:
                continue
            try:
                split = split_capital(sub.multiplier * model.model_size, ibs, PC_MODELS.get(model.code, Decimal(0)))
            except ValueError:  # CapitalBelowMinimum; caught as ValueError so this file names only split_capital
                own.append(Issue("capital.below_minimum", "draft.subscriptions", "a subscription's capital is below the model minimum for its accounts"))
                continue
            for ib, capital in split.items():
                state, change, cash_date = self._state(events[(sub.user_id, sub.model_id)], ib, trade_date, prev_accounts)
                ib_row = in_ib.get(ib)
                if ib_row is None:
                    missing.add(ib)
                row = {
                    "ib_account": ib,
                    "client_ref": refs.get(sub.user_id, ""),
                    "model_code": model.code,
                    "capital_usd": float(capital),
                    "account_value_usd": float(ib_row.ending_value) if ib_row else 0.0,
                    "status": state,
                    "effective_from": trade_date.isoformat(),
                    "permissions": model.permissions or [],
                    "mandate_ok": sub.user_id in mandate_ok,
                    "change": change,
                }
                if cash_date:
                    row["cash_date"] = cash_date
                accounts.append(row)
        accounts.sort(key=lambda a: (a["model_code"], a["ib_account"]))
        totals = defaultdict(lambda: [Decimal(0), 0])
        for a in accounts:
            totals[a["model_code"]][0] += Decimal(str(a["capital_usd"]))
            totals[a["model_code"]][1] += 1
        models = [
            {"model_code": c, "capital_total_usd": float(t), "account_count": n} for c, (t, n) in sorted(totals.items())
        ]
        return models, accounts, missing

    @staticmethod
    def _state(events, ib: str, trade_date: date, prev_accounts: set[str]) -> tuple[str, str, str | None]:
        """(status, change, cash_date). frozen/closed are never produced."""
        for e in events:
            if e.kind == AllotRdmpKind.ALLOTMENT and (
                e.status == AllotRdmpStatus.PENDING
                or (
                    e.status == AllotRdmpStatus.ACKNOWLEDGED
                    # acknowledged and not yet settled; with no expected date it stays "adding"
                    and (e.expected_cash_in is None or e.expected_cash_in.date() >= trade_date)
                )
            ):
                return "adding", "subscription", None
        if ib not in prev_accounts:
            return "new", "new", None
        due = [
            e.expected_cash_out.date()
            for e in events
            if e.kind == AllotRdmpKind.REDEMPTION
            and e.status in _REDEEMING
            and e.expected_cash_out is not None
            and e.expected_cash_out.date() >= trade_date
        ]
        if due:
            return "redeeming", "redemption", min(due).isoformat()
        return "active", "none", None

    # --- approve -------------------------------------------------------------

    def approve(self, trade_date: date, draft_digest: str, approver: User):
        if not _is_trading_day(_today_hkt()):
            raise HTTPException(
                status.HTTP_409_CONFLICT, "No allocation report can be approved on a weekend or US market holiday"
            )
        draft = self.build_draft(trade_date)
        if draft.activity_missing or draft.digest != draft_digest:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "The draft changed or its activity statement is not available; reload and review again"
            )
        staff_id = approver.firebase_uid
        if not _STAFF_ID.match(staff_id or ""):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Your staff id cannot be used as approved_by")
        doc = {
            **draft.content,
            "report_id": str(uuid.uuid4()),
            "sequence": draft.next_sequence,
            "as_of": datetime.now(_HKT).isoformat(timespec="seconds"),
            "prepared_by": "crm",
            "approved_by": staff_id,
        }
        try:
            sign(doc)
        except SigningUnavailable:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The signing key is not available") from None
        errors, warnings = check_issues(doc, draft.ctx, signed=True)
        errors = list(dict.fromkeys(draft.own_errors + errors))
        if errors:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                {"errors": [e.as_dict() for e in errors], "warnings": [w.as_dict() for w in warnings]},
            )
        try:
            row = self.repo.insert_snapshot(draft.trade_date, doc["sequence"], doc["report_id"], json.dumps(doc))
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise HTTPException(status.HTTP_409_CONFLICT, "Another report was approved at the same time; reload and try again") from None
        return row

    # --- draft & history wire views ------------------------------------------

    def get_draft_out(self, trade_date: date | None = None) -> DraftOut:
        d = self.build_draft(trade_date)
        found = self.repo.snapshot_for_trade_date(d.trade_date) if d.trade_date else None
        return DraftOut(
            tradeDate=d.trade_date.isoformat() if d.trade_date else None,
            sourceDay=d.source_day.isoformat() if d.source_day else None,
            nonTradingDay=d.non_trading_day.isoformat() if d.non_trading_day else None,
            activityMissing=d.activity_missing,
            deadlineHkt=SNAPSHOT_DEADLINE_HKT.strftime("%H:%M"),
            content=d.content,
            draftDigest=d.digest,
            errors=[e.as_dict() for e in d.errors],
            warnings=[w.as_dict() for w in d.warnings],
            activityDays=self._activity_days(),
            usHolidays=_US_HOLIDAY_STRS,
            latestSnapshot=self._snapshot_view(*found) if found else None,
        )

    def get_history(self, source_day: date) -> HistoryOut:
        days = self._activity_days()
        if not _is_trading_day(source_day):
            return HistoryOut(sourceDay=source_day.isoformat(), tradeDate=None, activityDays=days, snapshot=None)
        trade_date = next_trading_day(source_day)
        found = self.repo.snapshot_for_trade_date(trade_date)
        return HistoryOut(
            sourceDay=source_day.isoformat(),
            tradeDate=trade_date.isoformat(),
            activityDays=days,
            snapshot=self._snapshot_view(*found) if found else None,
        )

    @staticmethod
    def _activity_days() -> list[str]:
        return sorted({d.isoformat() for d in archived_activity_days()}, reverse=True)

    @staticmethod
    def _as_str_list(raw: str) -> list[str]:
        parsed = json.loads(raw)
        if not isinstance(parsed, list):
            return []
        return [x if isinstance(x, str) else json.dumps(x) for x in parsed]

    @classmethod
    def _snapshot_view(cls, snap, pc) -> SnapshotViewOut:
        doc = json.loads(snap.document)
        return SnapshotViewOut(
            sequence=snap.sequence,
            reportId=snap.report_id,
            tradeDate=snap.trade_date.isoformat(),
            sourceDay=previous_trading_day(snap.trade_date).isoformat(),
            createdAt=snap.created_at,
            approvedBy=doc["approved_by"],
            content={
                "fa_master": doc["fa_master"],
                "models": doc["models"],
                "accounts": doc["accounts"],
            },
            pc=None
            if pc is None
            else PcStatusOut(
                status=pc.status,
                errors=cls._as_str_list(pc.errors),
                warnings=cls._as_str_list(pc.warnings),
                checkedAt=pc.checked_at,
            ),
        )
