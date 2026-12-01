"""Post-trade allocation router — routes land here (BE-7).

Thin HTTP boundary, mirroring app/libs/allocation_matrix/router.py.
"""

from __future__ import annotations

from datetime import date as Date, datetime, timezone
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.libs.auth.actions import Action
from app.libs.auth.deps import require_action
from app.libs.post_trade_allocation.service import (
    PostTradeAllocationService,
    _format_date,
)
from app.models.users import User
from app.schemas.post_trade_allocation import (
    PostTradeAllocationView,
    PtaHistoryOut,
    PtaRunListOut,
)

router = APIRouter(prefix="/mobo", tags=["mobo"])


def _get_service(db: Annotated[Session, Depends(get_db)]) -> PostTradeAllocationService:
    return PostTradeAllocationService(db)


@router.get("/post-trade-allocation", response_model=PostTradeAllocationView)
def get_post_trade_allocation(
    service: Annotated[PostTradeAllocationService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.POST_TRADE_ALLOCATION_VIEW))],
    date: str | None = None,
) -> object:
    view = service.get_view(date)
    if view is None:
        # BE-10 row 9: "no data for that date" is a normal empty render, not a 404 —
        # synthesize the empty view here (mirrors the POST-handler pattern below),
        # echoing the requested date back (today's, if none was requested).
        raw_date = date.replace("-", "") if date else datetime.now(timezone.utc).strftime("%Y%m%d")
        view = PostTradeAllocationView(
            tradeDate=_format_date(raw_date),
            grandTotal=0.0,
            models=[],
        )
    return view


@router.get("/post-trade-allocation/runs", response_model=PtaRunListOut)
def list_post_trade_allocation_runs(
    service: Annotated[PostTradeAllocationService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.POST_TRADE_ALLOCATION_VIEW))],
    includeEmpty: bool = False,
) -> object:
    return service.list_runs(include_empty=includeEmpty)


@router.get("/post-trade-allocation/history", response_model=PtaHistoryOut)
def get_post_trade_allocation_history(
    service: Annotated[PostTradeAllocationService, Depends(_get_service)],
    _: Annotated[User, Depends(require_action(Action.POST_TRADE_ALLOCATION_VIEW))],
    *,
    from_date: Date,  # typed so a malformed date is a 422, not a 500
    to_date: Date,
    model_id: str | None = None,
) -> object:
    return service.get_history(from_date, to_date, model_id)

