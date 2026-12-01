"""MOCK — placeholder money data until real sources exist; delete with the purge plan.

The client portal portfolio/history and the RM client detail keep their wire
shape and are served from here (their legacy tables were dropped in 0055).
Deterministic: no randomness, no clock — everything derives from arguments.
"""

from __future__ import annotations

from decimal import Decimal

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
