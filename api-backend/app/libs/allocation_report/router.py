"""Allocation report router: review the day's draft, approve + sign it, browse historical snapshots."""

from __future__ import annotations

from datetime import date as Date
from typing import Annotated

from fastapi import APIRouter, Depends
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
    source_day: Date,  # IB activity statement date (YYYY-MM-DD); missing/malformed -> 422
    service: Annotated[AllocationReportService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_VIEW))],
) -> object:
    return service.get_history(source_day)


@router.post("/approve", response_model=ApproveOut)
def approve(
    body: ApproveIn,
    service: Annotated[AllocationReportService, Depends(_get_service)],
    user: Annotated[User, Depends(require_action(Action.ALLOCATION_REPORT_APPROVE))],
) -> object:
    row = service.approve(body.tradeDate, body.draftDigest, user)
    return ApproveOut(sequence=row.sequence, reportId=row.report_id, tradeDate=row.trade_date.isoformat())
