"""PostTradeAllocationService GET path: served from app/libs/mock_money.py.

The legacy tables are gone from this path, so no DB is needed -- the service
just delegates to the deterministic mock functions.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.libs import mock_money
from app.libs.post_trade_allocation.service import PostTradeAllocationService


@pytest.fixture
def service():
    return PostTradeAllocationService(db=None)  # ponytail: repo is only built, never queried here


def test_get_view_delegates_to_mock_for_dashed_and_raw_dates(service):
    expected = mock_money.mock_pta_view(date(2026, 6, 3))
    assert service.get_view("2026-06-03") == expected
    assert service.get_view("20260603") == expected


def test_get_view_unparseable_date_returns_none(service):
    assert service.get_view("not-a-date") is None


def test_get_view_without_date_uses_newest_run_day(service):
    newest = service.list_runs().runs[0].date
    assert service.get_view().tradeDate == newest


def test_get_view_is_deterministic_and_shaped(service):
    a, b = service.get_view("2026-06-03"), service.get_view("2026-06-03")
    assert a == b
    assert a.grandTotal == sum(m.traded for m in a.models)
    assert all(sum(c.pct for c in m.clientShares) == 100 for m in a.models)


def test_list_runs_newest_first_one_entry_per_day(service):
    runs = service.list_runs().runs
    dates = [r.date for r in runs]
    assert dates == sorted(dates, reverse=True)
    assert len(set(dates)) == len(dates)
    assert service.list_runs(include_empty=True) == service.list_runs()


def test_get_history_delegates_to_mock_and_ignores_model_id(service):
    expected = mock_money.mock_pta_history(date(2026, 6, 1), date(2026, 6, 12))
    assert service.get_history(date(2026, 6, 1), date(2026, 6, 12)) == expected
    assert service.get_history(date(2026, 6, 1), date(2026, 6, 12), model_id="x") == expected
