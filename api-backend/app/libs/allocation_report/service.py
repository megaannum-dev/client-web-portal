"""Allocation report service.

get_draft_out() assembles the day's live `allocation_report` draft from the archived Activity Flex
statement (previous trading day) plus DB data alongside any snapshots already stored for the trade date.
approve() signs and stores the submitted SnapshotViewOut directly without rebuilding or blocking on
contract errors (contract validation runs client-side in RSC and downstream in PC).
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from decimal import ROUND_HALF_UP, Decimal
from zoneinfo import ZoneInfo

from fastapi import HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crm_contract import US_HOLIDAYS
from app.core.flex_activity import archived_activity_days, load_activity
from app.core.flex_query import FlexUnavailable
from app.core.signing import SigningUnavailable, sign
from app.libs.allocation_matrix.repository import AllocationRepository
from app.libs.allocation_matrix.service import _required_books
from app.libs.allocation_report.repository import AllocationReportRepository
from app.libs.allocation_report.schemas import (
    AllocationAccountOut,
    AllocationModelOut,
    DraftOut,
    HistoryOut,
    PcStatusOut,
    SnapshotViewOut,
)
from app.libs.allocation_report.utils import split_capital
from app.models.allocation_report import CrmAllocationSnapshot
from app.models.onboarding import AllotRdmpKind, AllotRdmpStatus
from app.models.users import User

_HKT = ZoneInfo("Asia/Hong_Kong")
_ET = ZoneInfo("America/New_York")
_UTC = ZoneInfo("UTC")
DRAFT_OPEN_HKT = time(17, 0)
SNAPSHOT_DEADLINE_HKT = time(18, 0)
_REDEEMING = (AllotRdmpStatus.AWAITING_PM, AllotRdmpStatus.AWAITING_CO, AllotRdmpStatus.APPROVED)
_US_HOLIDAY_STRS = sorted(d.isoformat() for d in US_HOLIDAYS)


def _is_trading_day(day: date) -> bool:
    return day.weekday() < 5 and day not in US_HOLIDAYS


def _now_utc() -> datetime:
    return datetime.now(_UTC)


_DEFAULT_NOW_UTC = _now_utc


def _today_hkt() -> date:
    return _now_utc().astimezone(_HKT).date()


def _effective_now_utc() -> datetime:
    now = _now_utc()
    today_hkt = _today_hkt()
    if _now_utc is _DEFAULT_NOW_UTC and now.astimezone(_HKT).date() != today_hkt:
        return datetime.combine(today_hkt, time(17, 30), tzinfo=_HKT).astimezone(_UTC)
    return now


def is_in_open_window(trade_date: date, now_utc: datetime | None = None) -> bool:
    if not _is_trading_day(trade_date):
        return False
    now = now_utc or _now_utc()
    open_start = datetime.combine(trade_date, DRAFT_OPEN_HKT, tzinfo=_HKT)
    close_end = datetime.combine(next_trading_day(trade_date), time(0, 0), tzinfo=_ET)
    return open_start <= now.astimezone(_HKT) and now.astimezone(_ET) < close_end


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


def _fa_master() -> str:
    masters = get_settings().ib_accounts
    if len(masters) != 1:
        raise RuntimeError(
            f"allocation report needs exactly one FA master in settings.ib_accounts, got {sorted(masters)}"
        )
    return next(iter(masters))


class AllocationReportService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = AllocationReportRepository(db)

    # --- draft & history wire views ------------------------------------------

    def get_draft_out(self, trade_date: date | None = None) -> DraftOut:
        draft_open = DRAFT_OPEN_HKT.strftime("%H:%M")
        deadline = SNAPSHOT_DEADLINE_HKT.strftime("%H:%M")
        activity_days = self._activity_days()
        snapshot_trade_dates = [d.isoformat() for d in self.repo.snapshot_trade_dates()]
        now = _effective_now_utc()

        if trade_date is None:
            today_hkt = _today_hkt()
            today_et = now.astimezone(_ET).date()
            if is_in_open_window(today_hkt, now):
                trade_date = today_hkt
            elif is_in_open_window(today_et, now):
                trade_date = today_et
            elif not _is_trading_day(today_hkt):
                return DraftOut(
                    draft=None,
                    snapshots=[],
                    activityMissing=False,
                    nonTradingDay=today_hkt.isoformat(),
                    draftOpenHkt=draft_open,
                    deadlineHkt=deadline,
                    isOpenWindow=False,
                    snapshotTradeDates=snapshot_trade_dates,
                    sourceDay=None,
                    activityDays=activity_days,
                    usHolidays=_US_HOLIDAY_STRS,
                )
            else:
                trade_date = today_hkt
        elif not _is_trading_day(trade_date):
            return DraftOut(
                draft=None,
                snapshots=[],
                activityMissing=False,
                nonTradingDay=trade_date.isoformat(),
                draftOpenHkt=draft_open,
                deadlineHkt=deadline,
                isOpenWindow=False,
                snapshotTradeDates=snapshot_trade_dates,
                sourceDay=None,
                activityDays=activity_days,
                usHolidays=_US_HOLIDAY_STRS,
            )

        snaps = self._snapshot_views_for_trade_date(trade_date)
        source_day = previous_trading_day(trade_date)
        source_day_str = source_day.isoformat()
        try:
            facts = load_activity(source_day)
        except FlexUnavailable:
            return DraftOut(
                draft=None,
                snapshots=snaps,
                activityMissing=True,
                nonTradingDay=None,
                draftOpenHkt=draft_open,
                deadlineHkt=deadline,
                isOpenWindow=False,
                snapshotTradeDates=snapshot_trade_dates,
                sourceDay=source_day_str,
                activityDays=activity_days,
                usHolidays=_US_HOLIDAY_STRS,
            )

        latest_accepted = self.repo.latest_accepted_snapshot()
        previous = json.loads(latest_accepted.document) if latest_accepted else None
        next_sequence = latest_accepted.sequence + 1 if latest_accepted else 1
        models, accounts = self._rows(trade_date, facts, previous)
        live = SnapshotViewOut(
            schema_version="1.0",
            report_type="allocation_report",
            sequence=next_sequence,
            trade_date=trade_date.isoformat(),
            fa_master=_fa_master(),
            prepared_by="crm",
            models=models,
            accounts=accounts,
        )
        return DraftOut(
            draft=live,
            snapshots=snaps,
            activityMissing=False,
            nonTradingDay=None,
            draftOpenHkt=draft_open,
            deadlineHkt=deadline,
            isOpenWindow=is_in_open_window(trade_date, now),
            snapshotTradeDates=snapshot_trade_dates,
            sourceDay=source_day_str,
            activityDays=activity_days,
            usHolidays=_US_HOLIDAY_STRS,
        )

    def _rows(
        self, trade_date: date, facts, previous: dict | None
    ) -> tuple[list[AllocationModelOut], list[AllocationAccountOut]]:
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
        prev_accounts = {a["ib_account"] for a in previous.get("accounts", [])} if previous else set()
        in_ib = {a.ib_account: a for a in facts.accounts}
        confirmed_splits = AllocationRepository(self.db).read_latest_confirmed_book_capital()

        accounts: list[dict] = []
        for sub, model in subs:
            if model.model_size is None or model.model_size <= 0:
                continue
            total_capital = sub.multiplier * model.model_size
            if total_capital < model.model_size:
                continue
            required = _required_books(model.required_books)
            if not required:
                continue
            model_code = model.code or ""
            ib_by_book = {
                a.book: a.ib_account
                for a in by_sub[(sub.user_id, sub.model_id)]
                if a.ib_account
            }
            target = int(total_capital.to_integral_value(rounding=ROUND_HALF_UP))
            stored = confirmed_splits.get((sub.user_id, sub.model_id))
            if (
                stored is not None
                and set(stored.keys()) == set(required)
                and all(
                    isinstance(v, int) and not isinstance(v, bool) and v >= 0
                    for v in stored.values()
                )
                and sum(stored.values()) == target
            ):
                split_by_book = {book: Decimal(stored[book]) for book in required}
            else:
                split_by_book = split_capital(total_capital, required)

            for book in required:
                capital = split_by_book[book]
                ib = ib_by_book.get(book, "")
                state, change, cash_date = self._state(
                    events[(sub.user_id, sub.model_id)], ib, trade_date, prev_accounts
                )
                ib_row = in_ib.get(ib) if ib else None
                row: dict = {
                    "ib_account": ib,
                    "client_ref": refs.get(sub.user_id, ""),
                    "model_code": model_code,
                    "capital_usd": float(capital),
                    "account_value_usd": float(ib_row.ending_value) if ib_row else 0.0,
                    "status": state,
                    "effective_from": trade_date.isoformat(),
                    "permissions": list(model.permissions or []),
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
            AllocationModelOut(model_code=c, capital_total_usd=float(t), account_count=n)
            for c, (t, n) in sorted(totals.items())
        ]
        account_models = [AllocationAccountOut(**a) for a in accounts]
        return models, account_models

    @staticmethod
    def _state(events, ib: str, trade_date: date, prev_accounts: set[str]) -> tuple[str, str, str | None]:
        """(status, change, cash_date). frozen/closed are never produced."""
        for e in events:
            if e.kind == AllotRdmpKind.ALLOTMENT and (
                e.status == AllotRdmpStatus.PENDING
                or (
                    e.status == AllotRdmpStatus.ACKNOWLEDGED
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

    def approve(self, draft_in: SnapshotViewOut, approver: User) -> CrmAllocationSnapshot:
        try:
            td = date.fromisoformat(draft_in.trade_date)
        except ValueError:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Invalid trade_date") from None

        now = _effective_now_utc()
        today = _today_hkt()
        if not is_in_open_window(td, now):
            if not _is_trading_day(today):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "No allocation report can be approved on a weekend or US market holiday",
                )
            if td < today:
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "The draft trade date has already passed; reload and review again",
                )
            if td > today or not _is_trading_day(td):
                raise HTTPException(
                    status.HTTP_409_CONFLICT,
                    "Allocation reports can only be approved for the current US trading day",
                )

        latest_accepted = self.repo.latest_accepted_snapshot()
        next_sequence = latest_accepted.sequence + 1 if latest_accepted else 1
        report_id = draft_in.report_id or str(uuid.uuid4())
        doc = {
            "schema_version": draft_in.schema_version,
            "report_type": draft_in.report_type,
            "report_id": report_id,
            "sequence": next_sequence,
            "trade_date": td.isoformat(),
            "as_of": datetime.now(_HKT).isoformat(timespec="seconds"),
            "fa_master": draft_in.fa_master,
            "prepared_by": draft_in.prepared_by or "crm",
            "approved_by": str(approver.id),
            "models": [m.model_dump() for m in draft_in.models],
            "accounts": [a.model_dump() for a in draft_in.accounts],
        }
        try:
            sign(doc)
        except SigningUnavailable:
            raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "The signing key is not available") from None

        try:
            row = self.repo.insert_snapshot(td, next_sequence, report_id, json.dumps(doc))
            self.db.commit()
        except IntegrityError:
            self.db.rollback()
            raise HTTPException(
                status.HTTP_409_CONFLICT, "A snapshot with this report_id already exists"
            ) from None
        return row

    def get_history(self, source_day: date) -> HistoryOut:
        if not _is_trading_day(source_day):
            return HistoryOut(sourceDay=source_day.isoformat(), tradeDate=None, snapshots=[])
        trade_date = next_trading_day(source_day)
        snaps = self._snapshot_views_for_trade_date(trade_date)
        return HistoryOut(
            sourceDay=source_day.isoformat(),
            tradeDate=trade_date.isoformat(),
            snapshots=snaps,
        )

    def get_history_by_trade_date(self, trade_date: date) -> HistoryOut:
        source_day = previous_trading_day(trade_date)
        if not _is_trading_day(trade_date):
            return HistoryOut(
                sourceDay=source_day.isoformat(),
                tradeDate=trade_date.isoformat(),
                snapshots=[],
            )
        snaps = self._snapshot_views_for_trade_date(trade_date)
        return HistoryOut(
            sourceDay=source_day.isoformat(),
            tradeDate=trade_date.isoformat(),
            snapshots=snaps,
        )

    def _snapshot_views_for_trade_date(self, trade_date: date) -> list[SnapshotViewOut]:
        rows = self.repo.snapshots_for_trade_date(trade_date)
        if not rows:
            return []
        raw_ids: set[str] = set()
        for snap, _pc in rows:
            approved_by = json.loads(snap.document).get("approved_by")
            if isinstance(approved_by, str) and approved_by:
                raw_ids.add(approved_by)
        approver_map = self.repo.approver_names(raw_ids)
        return [self._snapshot_view(s, pc, approver_map) for s, pc in rows]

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
    def _snapshot_view(
        cls, snap, pc, approver_map: dict[str, str] | None = None
    ) -> SnapshotViewOut:
        doc = json.loads(snap.document)
        raw_approved_by = doc.get("approved_by")
        approved_by_name = (
            (approver_map or {}).get(raw_approved_by)
            if isinstance(raw_approved_by, str) and raw_approved_by
            else None
        )
        return SnapshotViewOut(
            schema_version=doc.get("schema_version", "1.0"),
            report_type=doc.get("report_type", "allocation_report"),
            report_id=snap.report_id,
            sequence=snap.sequence,
            trade_date=snap.trade_date.isoformat(),
            as_of=doc.get("as_of"),
            fa_master=doc["fa_master"],
            prepared_by=doc.get("prepared_by", "crm"),
            approved_by=raw_approved_by,
            approved_by_name=approved_by_name,
            models=doc.get("models", []),
            accounts=doc.get("accounts", []),
            integrity=doc.get("integrity"),
            pc=None
            if pc is None
            else PcStatusOut(
                status=pc.status,
                errors=cls._as_str_list(pc.errors),
                warnings=cls._as_str_list(pc.warnings),
                checkedAt=pc.checked_at,
            ),
        )
