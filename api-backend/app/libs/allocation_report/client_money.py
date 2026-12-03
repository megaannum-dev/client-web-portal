"""A client's real money figures, read from the daily allocation snapshot document."""

from __future__ import annotations

import json
import uuid
from datetime import date

from sqlalchemy.orm import Session

from app.libs.allocation_report.repository import AllocationReportRepository
from app.models.allocation_report import CrmAllocationSnapshot
from app.models.pm import ClientIbAccount


def client_accounts(db: Session, user_id: uuid.UUID) -> set[str]:
    rows = db.query(ClientIbAccount.ib_account).filter(
        ClientIbAccount.user_id == user_id, ClientIbAccount.ib_account.isnot(None)
    )
    return {r[0] for r in rows}


def latest_doc(db: Session, on_or_before: date | None = None) -> dict | None:
    """Document of the highest-sequence snapshot with trade_date <= on_or_before
    (the global latest when None)."""
    if on_or_before is None:
        row = AllocationReportRepository(db).latest_snapshot()
    else:
        row = (
            db.query(CrmAllocationSnapshot)
            .filter(CrmAllocationSnapshot.trade_date <= on_or_before)
            .order_by(CrmAllocationSnapshot.sequence.desc())
            .first()
        )
    return json.loads(row.document) if row else None


def sums(doc: dict, accounts: set[str]) -> tuple[float, float, dict[str, float]]:
    """(sum capital_usd, sum account_value_usd, {model_code: sum account_value_usd})
    over the doc's accounts that belong to `accounts`."""
    capital = value = 0.0
    by_model: dict[str, float] = {}
    for a in doc["accounts"]:
        if a["ib_account"] in accounts:
            capital += a["capital_usd"]
            value += a["account_value_usd"]
            by_model[a["model_code"]] = by_model.get(a["model_code"], 0.0) + a["account_value_usd"]
    return capital, value, by_model
