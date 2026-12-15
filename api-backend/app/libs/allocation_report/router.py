"""Allocation report router: review the day's draft, approve + sign it, browse historical snapshots."""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.libs.allocation_report.schemas import ApproveIn, ApproveOut, DraftOut, HistoryOut
from app.libs.allocation_report.service import AllocationReportService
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
    return service.get_draft_out(trade_date)


@router.get("/history", response_model=HistoryOut)
def get_history(
    service: Annotated[AllocationReportService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_VIEW))],
    trade_date: Date | None = None,
    source_day: Date | None = None,
) -> object:
    if trade_date is None and source_day is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "trade_date or source_day is required")
    if trade_date is not None:
        return service.get_history_by_trade_date(trade_date)
    return service.get_history(source_day)


@router.post("/approve", response_model=ApproveOut)
def approve(
    body: ApproveIn,
    service: Annotated[AllocationReportService, Depends(_get_service)],
    user: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_APPROVE))],
) -> object:
    row = service.approve(body.draft, user)
    return ApproveOut(sequence=row.sequence, reportId=row.report_id, tradeDate=row.trade_date.isoformat())
