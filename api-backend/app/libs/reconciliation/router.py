from __future__ import annotations

import logging
from datetime import date
from decimal import Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.libs.auth.actions import Action
from app.libs.auth.deps import require_action
from app.libs.reconciliation.service import build_view as build_unified_view
from app.models.reconciliation import Order, Trade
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


class AllocRow(BaseModel):
    grain: Literal["order", "execution"]
    accountId: str | None
    orderID: str | None
    tradeID: str | None
    symbol: str | None
    tradeDate: str | None
    buySell: str | None
    quantity: Decimal | None


def _alloc_row(grain: Literal["order", "execution"], rec: Order | Trade) -> AllocRow:
    return AllocRow(
        grain=grain,
        accountId=rec.accountId,
        orderID=rec.orderID,
        tradeID=rec.tradeID,
        symbol=rec.symbol,
        tradeDate=rec.tradeDate,
        buySell=rec.buySell,
        quantity=rec.quantity,
    )


@router.get("/account-allocations", response_model=list[AllocRow])
def get_account_allocations(
    db: Annotated[Session, Depends(get_db)],
    _: Annotated[User, Depends(require_action(Action.RECON_VIEW))],
    day: date,
) -> list[AllocRow]:
    """ALLOC rows for one ET session date.

    `day` is required ISO (YYYY-MM-DD). Rows are matched on `tradeDate`
    stored as YYYYMMDD. This is the account-allocation channel; these
    rows are excluded from `/executions`.
    """
    token = day.strftime("%Y%m%d")
    orders = (
        db.execute(
            select(Order)
            .where(Order.tradeDate == token, Order.buySell == "ALLOC")
            .order_by(Order.dateTime, Order.orderID)
        )
        .scalars()
        .all()
    )
    trades = (
        db.execute(
            select(Trade)
            .where(Trade.tradeDate == token, Trade.buySell == "ALLOC")
            .order_by(Trade.dateTime, Trade.tradeID)
        )
        .scalars()
        .all()
    )
    rows = [_alloc_row("order", rec) for rec in orders] + [
        _alloc_row("execution", rec) for rec in trades
    ]
    logger.info(
        "ALLOC rows for %s: %s",
        day.isoformat(),
        [row.model_dump(mode="json") for row in rows],
    )
    return rows
