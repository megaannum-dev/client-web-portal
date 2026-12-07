from __future__ import annotations

import logging
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.libs.auth.actions import Action
from app.libs.auth.deps import require_action
from app.libs.reconciliation.pc_records import allocation_board
from app.libs.reconciliation.service import build_view as build_unified_view
from app.models.users import User
from app.schemas.unified_execution import UnifiedExecutionsViewOut

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/mobo", tags=["mobo"])


@router.get("/executions", response_model=UnifiedExecutionsViewOut)
def get_executions(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(require_action(Action.RECON_VIEW))],
    day: date | None = None,
) -> UnifiedExecutionsViewOut:
    """Unified CRM+IB+PC executions for one ET session date.

    `day` is a real ISO date (YYYY-MM-DD), unlike the legacy `/trade-records`
    route's raw YYYYMMDD token — FastAPI validates it. Day-scoping is on each
    row's `trade_date` (the ET session date), not `txn_time_utc`. Omitted ->
    the latest day across all sources.

    Always queries all three sources (CRM+IB+PC) at every grain. If a source
    can't be read it's dropped with a fixed warning and the response stays
    200 — unless EVERY source failed, in which case this raises 502 (an
    empty 200 there would misleadingly read as "nothing traded"). Empty
    `rows` on a real day is otherwise a normal 200, not a 404.
    """
    return build_unified_view(db, day=day)


class AllocPair(BaseModel):
    order_ref: str
    ib_account: str
    quantity: int | None
    avg_price: float | None
    commission_usd: float | None
    client_ref: str | None
    model_code: str | None
    broken: bool
    pc_quantity: int | None
    ib_quantity: int | None


class AccountAllocationsOut(BaseModel):
    day: date
    split_differs: int
    orders: int
    quantity_filled: int
    client_accounts: int
    pairs: list[AllocPair]


@router.get("/account-allocations", response_model=AccountAllocationsOut)
def get_account_allocations(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(require_action(Action.RECON_VIEW))],
    day: date,
) -> AccountAllocationsOut:
    """PC/IB allocation pairs for one ET session date.

    `day` is required ISO (YYYY-MM-DD). Each pair is one order_ref plus
    ib_account. ALLOC executions stay off `/executions`.
    """
    board = allocation_board(db, day)
    logger.info(
        "account allocations %s: split_differs=%s orders=%s pairs=%s",
        day.isoformat(),
        board["split_differs"],
        board["orders"],
        len(board["pairs"]),
    )
    return AccountAllocationsOut(**board)
