"""Allocation report router: review the day's draft, approve + sign it, read the history."""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.libs.allocation_report.schemas import ApproveIn, ApproveOut, DraftOut, SnapshotListOut
from app.libs.allocation_report.service import SNAPSHOT_DEADLINE_HKT, AllocationReportService
from app.libs.auth.actions import Action
from app.libs.auth.deps import require_action
from app.models.users import User

router = APIRouter(prefix="/pm/allocation-report", tags=["pm"])


def _get_service(db: Annotated[Session, Depends(get_db)]) -> AllocationReportService:
    return AllocationReportService(db)


@router.get("/draft", response_model=DraftOut)
def get_draft(
    service: Annotated[AllocationReportService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_VIEW))],
    trade_date: Date | None = None,  # typed so a malformed date is a 422
) -> object:
    d = service.build_draft(trade_date)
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
    )


@router.post("/approve", response_model=ApproveOut)
def approve(
    body: ApproveIn,
    service: Annotated[AllocationReportService, Depends(_get_service)],
    user: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_APPROVE))],
) -> object:
    row = service.approve(body.tradeDate, body.draftDigest, user)
    return ApproveOut(sequence=row.sequence, reportId=row.report_id, tradeDate=row.trade_date.isoformat())


@router.get("/snapshots", response_model=SnapshotListOut)
def list_snapshots(
    service: Annotated[AllocationReportService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_VIEW))],
) -> object:
    return service.list_snapshots()
