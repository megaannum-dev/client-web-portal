"""Unit tests for app.core.ib_ingest.ingest_day.

Layer isolation: `ib_async` is not installed in this venv (it's an optional,
lazily-imported dependency of the "live" Flex transport), so it's faked here
the same way tests/core/test_flex_query_live_date.py fakes it -- a
`types.ModuleType` stub with a `FlexReport` class installed into
`sys.modules["ib_async"]`, and the shared `_download_flex_report` lru_cache
is never left dirty across tests (bypassed entirely here via
`download_day`'s own `.__wrapped__` call, so no `cache_clear()` is needed).

`flex_import.load` is faked with a tiny in-memory dedup double (keyed the same
way the real one is: orderID / tradeID) instead of hitting a real DB -- the
unit under test is ingest_day's fetch/verify/store/ordering logic, which the
real loader's own test suite doesn't cover.

Run: .venv/Scripts/python.exe -m pytest -q tests/core/test_ib_ingest.py
"""

from __future__ import annotations

import types
from datetime import date, datetime, time
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from pydantic import ValidationError

from app.core import flex_query as flex_query_module
from app.core import ib_ingest as service_module
from app.core import storage as storage_module
from app.core.config import Settings
from app.core.ib_ingest import (
    IngestFailed,
    MarketStillOpen,
    fetch_and_archive_day,
    ingest_day,
)
from app.core.storage import Bucket, get_storage

_ET = ZoneInfo("America/New_York")


def _good_xml(
    day: date, *, order_id: str = "111", exec_id: str = "222", trade_id: str = "333"
) -> bytes:
    d = f"{day:%Y%m%d}"
    return f"""<FlexQueryResponse queryName="Test" type="TCF">
<FlexStatements count="1">
<FlexStatement accountId="U1" fromDate="{d}" toDate="{d}" period="Today" whenGenerated="{d};180500">
<TradeConfirms>
<Order accountId="U1" symbol="AAPL" orderID="{order_id}" execID="" tradeDate="{d}" buySell="BUY" quantity="10" price="1.0" amount="10" levelOfDetail="ORDER" />
<TradeConfirm accountId="U1" symbol="AAPL" orderID="{order_id}" execID="{exec_id}" tradeID="{trade_id}" tradeDate="{d}" buySell="BUY" quantity="10" price="1.0" amount="10" levelOfDetail="EXECUTION" />
</TradeConfirms>
</FlexStatement>
</FlexStatements>
</FlexQueryResponse>""".encode()


def _book_trade_xml(
    day: date, *, trade_id: str = "897816102", order_id: str = "4880115361"
) -> bytes:
    """Mirrors the real archive row at crm_filesystem/ib_flex/trade-confirm/
    2026-08/ib_trades_20260811.xml -- a BookTrade option expiry/assignment
    execution with an empty execID. tradeID is IB's only stable identifier
    on this row; see app/core/flex_import.py's dedup comment."""
    d = f"{day:%Y%m%d}"
    return f"""<FlexQueryResponse queryName="Test" type="TCF">
<FlexStatements count="1">
<FlexStatement accountId="U17935787" fromDate="{d}" toDate="{d}" period="Today" whenGenerated="{d};180500">
<TradeConfirms>
<TradeConfirm accountId="U17935787" symbol="QQQ   260811C00735000" transactionType="BookTrade" tradeID="{trade_id}" orderID="{order_id}" execID="" tradeDate="{d}" buySell="SELL" quantity="-1" price="0" amount="0" levelOfDetail="EXECUTION" />
</TradeConfirms>
</FlexStatement>
</FlexStatements>
</FlexQueryResponse>""".encode()


_FAIL_XML = (
    b"<FlexStatementResponse><Status>Fail</Status>"
    b"<ErrorCode>1015</ErrorCode><ErrorMessage>bad token</ErrorMessage></FlexStatementResponse>"
)


class FakeReport:
    """Stands in for ib_async.FlexReport. `.data` is the raw bytes attribute
    `download_day` reads; `calls` records every construction so tests can
    assert the market-hours guard refuses to even try a download."""

    calls: list[str] = []
    data_to_return: bytes = b""

    def __init__(self, token: str, query_id: str) -> None:
        FakeReport.calls.append(f"{token}:{query_id}")
        self.data = FakeReport.data_to_return


class FakeLoader:
    """In-memory stand-in for app.core.flex_import.replace_day: deletes rows
    for `day`, then dedups incoming rows against remaining cross-day rows."""

    def __init__(self) -> None:
        self.orders: list[dict[str, object]] = []
        self.trades: list[dict[str, object]] = []
        self.summaries: list[dict[str, object]] = []
        self.calls: list[dict[str, object]] = []

    def __call__(self, day, order_rows, trade_rows, summary_rows, *, batch_size=1000, conn=None):
        day_str = f"{day:%Y%m%d}"
        self.calls.append({"day": day, "batch_size": batch_size, "conn": conn})

        self.summaries = [r for r in self.summaries if r.get("tradeDate") != day_str]
        self.trades = [r for r in self.trades if r.get("tradeDate") != day_str]
        self.orders = [r for r in self.orders if r.get("tradeDate") != day_str]

        order_ids = {(r.get("orderID"), r.get("accountId")) for r in self.orders}
        trade_ids = {(r.get("tradeID"), r.get("accountId")) for r in self.trades}
        fresh_orders = []
        for r in order_rows:
            k = (r.get("orderID"), r.get("accountId"))
            if k not in order_ids:
                order_ids.add(k)
                fresh_orders.append(r)
        fresh_trades = []
        for r in trade_rows:
            k = (r.get("tradeID"), r.get("accountId"))
            if k not in trade_ids:
                trade_ids.add(k)
                fresh_trades.append(r)

        self.orders.extend(fresh_orders)
        self.trades.extend(fresh_trades)
        self.summaries.extend(summary_rows)
        return (
            len(fresh_orders), len(order_rows) - len(fresh_orders),
            len(fresh_trades), len(trade_rows) - len(fresh_trades),
            len(summary_rows), 0,
        )


@pytest.fixture(autouse=True)
def _isolate(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    settings = Settings(  # type: ignore[call-arg]
        storage_root=str(tmp_path), ib_flex_token="tok", ib_flex_query_id="qid",
        ib_before_market=time(9, 30), ib_after_market=time(18, 0),
    )
    monkeypatch.setattr(storage_module, "get_settings", lambda: settings)
    monkeypatch.setattr(flex_query_module, "get_settings", lambda: settings)
    monkeypatch.setattr(service_module, "get_settings", lambda: settings)
    get_storage.cache_clear()

    monkeypatch.setitem(__import__("sys").modules, "ib_async", _stub_ib_async())
    # _flex_date_range imports ib_async.flexreport.FLEXREPORT_URL only when this
    # env var is unset -- ib_async is faked here (no real flexreport submodule),
    # so pre-seed it the same way tests/core/test_flex_query_live_date.py does.
    monkeypatch.setenv("IB_FLEXREPORT_URL", "https://example.test/flex?")
    FakeReport.calls = []
    FakeReport.data_to_return = b""

    loader = FakeLoader()
    monkeypatch.setattr(service_module.flex_import, "replace_day", loader)

    yield loader

    get_storage.cache_clear()


def _stub_ib_async() -> types.ModuleType:
    mod = types.ModuleType("ib_async")
    mod.FlexReport = FakeReport
    return mod


def _canonical_key(day: date) -> str:
    return f"trade-confirm/{day:%Y-%m}/ib_trades_{day:%Y%m%d}.xml"


# --- 1. Idempotency -----------------------------------------------------------------


def test_second_ingest_of_same_day_replaces_idempotently(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    FakeReport.data_to_return = _good_xml(day)

    first = ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))
    second = ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))

    assert first == (1, 0, 1, 0, 0, 0)
    assert second == (1, 0, 1, 0, 0, 0)
    assert len(_isolate.orders) == 1
    assert len(_isolate.trades) == 1
    assert _isolate.calls[0]["day"] == day
    assert _isolate.calls[1]["day"] == day


def test_null_exec_id_booktrade_row_dedups_on_trade_id(_isolate: FakeLoader) -> None:
    """BookTrade expiry/assignment rows carry execID="" -- tradeID is the
    only stable key IB gives them (see the real archive row this XML
    mirrors). Re-ingesting the same day must keep exactly one row."""
    day = date(2026, 8, 11)
    FakeReport.data_to_return = _book_trade_xml(day)

    first = ingest_day(day, now=datetime(2026, 8, 12, 10, 0, tzinfo=_ET))
    second = ingest_day(day, now=datetime(2026, 8, 12, 10, 0, tzinfo=_ET))

    assert first == (0, 0, 1, 0, 0, 0)
    assert second == (0, 0, 1, 0, 0, 0)
    assert len(_isolate.trades) == 1


# --- 2. Write-only-on-valid -----------------------------------------------------------


def test_fail_envelope_leaves_no_canonical_key_or_tmp(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    FakeReport.data_to_return = _FAIL_XML

    with pytest.raises(IngestFailed):
        ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))

    root = get_storage(Bucket.IB_FLEX)._root  # type: ignore[attr-defined]
    assert not (root / _canonical_key(day)).exists()
    assert list(root.rglob("*.tmp")) == []
    assert _isolate.calls == []  # load() never reached


# --- 3. Round-trip --------------------------------------------------------------------


def test_stored_fetcher_reads_back_what_was_ingested(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    FakeReport.data_to_return = _good_xml(day)

    ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))

    rows = flex_query_module.StoredFetcher().fetch(day)
    assert len(rows.orders) == 1
    assert len(rows.fills) == 1
    assert rows.orders[0]["orderID"] == "111"
    assert rows.fills[0]["execID"] == "222"


# --- 4. The market-hours guard ---------------------------------------------------------


def test_guard_refuses_today_during_market_hours_and_allows_outside(
    _isolate: FakeLoader,
) -> None:
    """Same-day trade ingest is refused until ib_after_market ET (18:00)."""
    today = date(2026, 9, 21)
    FakeReport.data_to_return = _good_xml(today)

    for h, m in ((0, 1), (9, 29), (9, 30), (17, 59)):
        with pytest.raises(MarketStillOpen):
            ingest_day(today, now=datetime(2026, 9, 21, h, m, tzinfo=_ET))
    assert len(FakeReport.calls) == 0

    ingest_day(today, now=datetime(2026, 9, 21, 18, 0, tzinfo=_ET))
    assert len(FakeReport.calls) == 1  # close instant is allowed

    yesterday = date(2026, 9, 20)
    FakeReport.data_to_return = _good_xml(yesterday)
    ingest_day(yesterday, now=datetime(2026, 9, 21, 10, 0, tzinfo=_ET))
    assert len(FakeReport.calls) == 2


# --- 5. Strict trade XML validation, pre-close whenGenerated & archive helper ----------


def test_empty_trade_confirms_container_is_accepted(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    d = f"{day:%Y%m%d}"
    FakeReport.data_to_return = (
        f'<FlexQueryResponse queryName="Test" type="TCF">'
        f'<FlexStatements count="1">'
        f'<FlexStatement accountId="U1" fromDate="{d}" toDate="{d}" whenGenerated="{d};180500">'
        f"<TradeConfirms />"
        f"</FlexStatement></FlexStatements></FlexQueryResponse>"
    ).encode()

    counts = ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))
    assert counts == (0, 0, 0, 0, 0, 0)
    assert (get_storage(Bucket.IB_FLEX)._root / _canonical_key(day)).exists()  # type: ignore[attr-defined]


def test_empty_af_trades_container_is_accepted(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    d = f"{day:%Y%m%d}"
    FakeReport.data_to_return = (
        f'<FlexQueryResponse queryName="Test" type="AF">'
        f'<FlexStatements count="1">'
        f'<FlexStatement accountId="U1" fromDate="{d}" toDate="{d}" whenGenerated="{d};180500">'
        f"<Trades />"
        f"</FlexStatement></FlexStatements></FlexQueryResponse>"
    ).encode()

    counts = ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))
    assert counts == (0, 0, 0, 0, 0, 0)


def test_nav_only_af_xml_is_rejected(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    d = f"{day:%Y%m%d}"
    FakeReport.data_to_return = (
        f'<FlexQueryResponse queryName="NAV" type="AF">'
        f'<FlexStatements count="1">'
        f'<FlexStatement accountId="U1" fromDate="{d}" toDate="{d}" whenGenerated="{d};180500">'
        f'<ChangeInNAV accountId="U1" endingValue="1000" />'
        f"</FlexStatement></FlexStatements></FlexQueryResponse>"
    ).encode()

    with pytest.raises(IngestFailed, match="<Trades>"):
        ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))
    assert _isolate.calls == []
    assert not (get_storage(Bucket.IB_FLEX)._root / _canonical_key(day)).exists()  # type: ignore[attr-defined]


def test_tcf_xml_missing_trade_confirms_is_rejected(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    d = f"{day:%Y%m%d}"
    FakeReport.data_to_return = (
        f'<FlexQueryResponse queryName="Test" type="TCF">'
        f'<FlexStatements count="1">'
        f'<FlexStatement accountId="U1" fromDate="{d}" toDate="{d}" whenGenerated="{d};180500" />'
        f"</FlexStatements></FlexQueryResponse>"
    ).encode()

    with pytest.raises(IngestFailed, match="<TradeConfirms>"):
        ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))
    assert _isolate.calls == []


def test_pre_close_when_generated_on_today_is_rejected(_isolate: FakeLoader) -> None:
    today = date(2026, 9, 21)
    d = f"{today:%Y%m%d}"
    FakeReport.data_to_return = _good_xml(today).replace(
        f'whenGenerated="{d};180500"'.encode(),
        f'whenGenerated="{d};091500"'.encode(),
    )

    with pytest.raises(MarketStillOpen, match="before market close"):
        ingest_day(today, now=datetime(2026, 9, 21, 18, 5, tzinfo=_ET))
    assert _isolate.calls == []
    assert not (get_storage(Bucket.IB_FLEX)._root / _canonical_key(today)).exists()  # type: ignore[attr-defined]


def test_wrong_to_date_on_empty_xml_is_rejected(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    wrong = "20260914"
    FakeReport.data_to_return = (
        f'<FlexQueryResponse queryName="Test" type="TCF">'
        f'<FlexStatements count="1">'
        f'<FlexStatement accountId="U1" fromDate="{wrong}" toDate="{wrong}" whenGenerated="{wrong};180500">'
        f"<TradeConfirms />"
        f"</FlexStatement></FlexStatements></FlexQueryResponse>"
    ).encode()

    with pytest.raises(IngestFailed, match="toDate"):
        ingest_day(day, now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET))
    assert _isolate.calls == []


def test_fetch_and_archive_day_overwrite_only_if_changed(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    now = datetime(2026, 9, 16, 10, 0, tzinfo=_ET)
    FakeReport.data_to_return = _good_xml(day, trade_id="333")

    assert fetch_and_archive_day(day, now=now, overwrite_only_if_changed=True) is True
    assert fetch_and_archive_day(day, now=now, overwrite_only_if_changed=True) is False

    FakeReport.data_to_return = _good_xml(day, trade_id="444")
    assert fetch_and_archive_day(day, now=now, overwrite_only_if_changed=True) is True
    stored = (get_storage(Bucket.IB_FLEX)._root / _canonical_key(day)).read_bytes()  # type: ignore[attr-defined]
    assert b'tradeID="444"' in stored
    assert _isolate.calls == []  # never touches DB


def test_fetch_and_archive_day_forwards_query_id_override(_isolate: FakeLoader) -> None:
    day = date(2026, 9, 15)
    FakeReport.data_to_return = _good_xml(day)

    assert fetch_and_archive_day(
        day,
        now=datetime(2026, 9, 16, 10, 0, tzinfo=_ET),
        query_id_override="override-qid-999",
    ) is True
    assert FakeReport.calls == ["tok:override-qid-999"]


def test_settings_reject_inverted_market_window() -> None:
    with pytest.raises(ValidationError):
        Settings(ib_before_market=time(18, 0), ib_after_market=time(9, 30))
    with pytest.raises(ValidationError):
        Settings(ib_before_market=time(9, 30), ib_after_market=time(9, 30))
