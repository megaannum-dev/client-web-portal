"""MOCK — placeholder money data until real sources exist; delete with the purge plan.

Every endpoint that used to read the legacy post-trade-allocation / client
portfolio tables keeps its wire shape and is served from here instead.
Deterministic: no randomness, no clock — everything derives from arguments.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from app.schemas.post_trade_allocation import (
    PostTradeAllocationView,
    PtaClientShareOut,
    PtaHistoryEntryOut,
    PtaHistoryOut,
    PtaModelOut,
    PtaRunListEntryOut,
    PtaRunListOut,
)

# ---------- Client portfolio / RM client detail ----------
MOCK_CASH_DEPOSIT = Decimal("100000")
MOCK_AMOUNT_IN_TRADE = Decimal("25000")
MOCK_PREVIOUS_AMOUNT_IN_TRADE = Decimal("24000")
MOCK_UPDATED_AT = None


def mock_history_total(i: int, n: int) -> Decimal:
    """Point `i` of `n`: linear ramp 0 -> MOCK_AMOUNT_IN_TRADE (a lone point sits at the top)."""
    if n <= 1:
        return MOCK_AMOUNT_IN_TRADE
    return MOCK_AMOUNT_IN_TRADE * i / (n - 1)


# ---------- Post-trade allocation money charts ----------
_CLIENTS = [  # (id, name, pct) — pct sums to 100
    ("mock-client-a", "Mock Client A", 50),
    ("mock-client-b", "Mock Client B", 30),
    ("mock-client-c", "Mock Client C", 20),
]
_MODELS = [("mock-model-1", "Mock Model One", "U0000001"), ("mock-model-2", "Mock Model Two", "U0000002")]


def _weekdays_back(end: date, count: int) -> list[date]:
    out: list[date] = []
    d = end
    while len(out) < count:
        if d.weekday() < 5:
            out.append(d)
        d -= timedelta(days=1)
    return out


def _mock_traded(d: date, salt: int = 0) -> float:
    return float(((d.toordinal() + salt) % 9 - 3) * 1000)  # signed, -3000..5000


def mock_pta_view(trade_date: date) -> PostTradeAllocationView:
    models = []
    for k, (mid, name, acct) in enumerate(_MODELS):
        traded = _mock_traded(trade_date, k)
        units_total = 100.0
        models.append(
            PtaModelOut(
                id=mid,
                name=name,
                acct=acct,
                traded=traded,
                unitsTotal=units_total,
                clientShares=[
                    PtaClientShareOut(
                        clientId=cid,
                        name=cname,
                        units=units_total * pct / 100,
                        allocated=traded * pct / 100,
                        pct=pct,
                    )
                    for cid, cname, pct in _CLIENTS
                ],
            )
        )
    return PostTradeAllocationView(
        tradeDate=trade_date.isoformat(),
        grandTotal=sum(m.traded for m in models),
        models=models,
    )


def mock_pta_runs(today: date, include_empty: bool) -> PtaRunListOut:
    # ponytail: include_empty is accepted for signature parity; mock days are never empty.
    days = _weekdays_back(today, 10)
    return PtaRunListOut(
        runs=[
            PtaRunListEntryOut(
                date=d.isoformat(), grandTotal=_mock_traded(d, 0) + _mock_traded(d, 1)
            )
            for d in days
        ]
    )


def mock_pta_history(from_date: date, to_date: date) -> PtaHistoryOut:
    series = []
    d = from_date
    while d <= to_date:
        if d.weekday() < 5:
            series.append(
                PtaHistoryEntryOut(date=d.isoformat(), pnl=_mock_traded(d, 0) + _mock_traded(d, 1))
            )
        d += timedelta(days=1)
    return PtaHistoryOut(series=series)
