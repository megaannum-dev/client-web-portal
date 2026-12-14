"""Allocation report helpers: interim capital split and client money aggregation from accepted snapshots."""

from __future__ import annotations

import json
import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy.orm import Session

from app.libs.allocation_report.repository import AllocationReportRepository
from app.models.pm import ClientIbAccount


class CapitalBelowMinimum(ValueError):
    pass


def split_capital(capital: Decimal, accounts: list[str], minimum: Decimal) -> dict[str, Decimal]:
    """`accounts` is ordered by book (dt, pt, inb). Raises CapitalBelowMinimum if capital < len(accounts) * minimum.

    ponytail: interim rule until the trading team defines how a subscription's capital is spread over its
    accounts: every account gets the model minimum and the first (book dt, pt, inb) takes the remainder.
    """
    floor = len(accounts) * minimum
    if capital < floor:
        raise CapitalBelowMinimum("capital is below the model minimum for this many accounts")
    out = {a: minimum for a in accounts}
    if accounts:
        out[accounts[0]] += capital - floor
    return out


def client_accounts(db: Session, user_id: uuid.UUID) -> set[str]:
    rows = db.query(ClientIbAccount.ib_account).filter(
        ClientIbAccount.user_id == user_id, ClientIbAccount.ib_account.isnot(None)
    )
    return {r[0] for r in rows}


def latest_doc(db: Session, on_or_before: date | None = None) -> dict | None:
    """Document of the latest PC-accepted snapshot with trade_date <= on_or_before
    (the global latest accepted snapshot when None)."""
    row = AllocationReportRepository(db).latest_accepted_snapshot(on_or_before)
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
