"""Activity Flex ingest: parse, archive-last, gap fill. Fake accounts only."""

from __future__ import annotations

import asyncio
from datetime import date, datetime, time
from decimal import Decimal
from io import BytesIO
from zoneinfo import ZoneInfo

import pytest

from app.core import flex_activity as fa
from app.core import ib_ingest
from app.core import storage
from app.core.config import Settings
from app.core.flex_query import FlexUnavailable
from app.core.ib_ingest import IngestFailed, MarketStillOpen
from app.libs.post_trade_allocation import scheduler as sched

DAY = date(2026, 6, 9)
_NOW = datetime(2026, 6, 10, 19, 0, tzinfo=ZoneInfo("America/New_York"))


def _client(acct: str, opened: str, value: str, to: str = "20260609") -> str:
    return (
        f'<FlexStatement accountId="{acct}" toDate="{to}">'
        f'<AccountInformation accountId="{acct}" dateOpened="{opened}"/>'
        f'<ChangeInNAV accountId="{acct}" endingValue="{value}"/>'
        "</FlexStatement>"
    )


def _xml(*statements: str) -> bytes:
    body = "".join(statements)
    return f'<FlexQueryResponse type="AF"><FlexStatements>{body}</FlexStatements></FlexQueryResponse>'.encode()


MASTER = '<FlexStatement accountId="F1000001" toDate="20260609"/>'
GOOD = _xml(MASTER, _client("U2000001", "20240105", "1234.50"), _client("DU3000002", "20250301", "99"))


def test_parse_ok():
    facts = fa.parse(GOOD)
    assert facts.fa_master == "F1000001"
    assert facts.statement_date == DAY
    assert [(a.ib_account, a.date_opened, a.ending_value) for a in facts.accounts] == [
        ("U2000001", date(2024, 1, 5), Decimal("1234.50")),
        ("DU3000002", date(2025, 3, 1), Decimal("99")),
    ]


def test_parse_accepts_handle():
    assert fa.parse(BytesIO(GOOD)).fa_master == "F1000001"


@pytest.mark.parametrize(
    "raw",
    [
        b"<not xml",
        b"<Other/>",
        _xml(),  # no statements
        _xml(_client("U2000001", "20240105", "1")),  # no master
        _xml(MASTER, '<FlexStatement accountId="F1000002" toDate="20260609"/>'),  # two masters
        _xml(MASTER, '<FlexStatement accountId="X123" toDate="20260609"/>'),  # bad account
        _xml(MASTER, _client("U2000001", "20240105", "1", to="20260608")),  # toDate differs
        _xml(MASTER, _client("U2000001", "20240105", "1"), _client("U2000001", "20240105", "1")),
        _xml(MASTER, _client("U2000001", "2024-01-05", "1")),  # bad date
        _xml(MASTER, _client("U2000001", "20240105", "abc")),  # bad number
        _xml(MASTER, _client("U2000001", "20240105", "NaN")),  # non-finite
        _xml(MASTER, '<FlexStatement accountId="U2000001" toDate="20260609"/>'),  # missing children
    ],
)
def test_parse_errors(raw):
    with pytest.raises(fa.ActivityParseError):
        fa.parse(raw)


def test_parse_error_never_echoes_values():
    with pytest.raises(fa.ActivityParseError) as exc:
        fa.parse(_xml(MASTER, _client("U2000001", "20240105", "SECRET")))
    assert "SECRET" not in str(exc.value)


class _Storage:
    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}

    def save_at(self, handle, key):
        self.files[key] = handle.read()

    def open(self, key):
        if key not in self.files:
            raise FileNotFoundError(key)
        return BytesIO(self.files[key])

    def list(self, subdir):
        return [
            storage.StoredFile(k, k.rsplit("/", 1)[-1], len(v), None, None)
            for k, v in self.files.items()
            if k.startswith(subdir + "/")
        ]


@pytest.fixture
def store(monkeypatch):
    s = _Storage()
    monkeypatch.setattr(fa, "get_storage", lambda bucket: s)
    return s


def _download(monkeypatch, raw: bytes) -> None:
    monkeypatch.setattr(fa, "download_activity_day", lambda day: raw)


def test_ingest_archives_then_loads(monkeypatch, store):
    _download(monkeypatch, GOOD)
    fa.ingest_activity_day(DAY, now=_NOW)
    assert list(store.files) == ["activity/2026-06/ib_activity_20260609.xml"]
    assert fa.archived_activity_days() == [DAY]
    assert fa.load_activity(DAY).accounts[0].ib_account == "U2000001"


def test_load_missing_raises(store):
    with pytest.raises(FlexUnavailable):
        fa.load_activity(DAY)


@pytest.mark.parametrize(
    "raw,exc",
    [
        (b"<FlexStatementResponse><Status>Fail</Status></FlexStatementResponse>", IngestFailed),
        (b"<junk", fa.ActivityParseError),
        (_xml(MASTER.replace("20260609", "20260608")), IngestFailed),  # wrong range
    ],
)
def test_failed_ingest_leaves_no_file(monkeypatch, store, raw, exc):
    _download(monkeypatch, raw)
    with pytest.raises(exc):
        fa.ingest_activity_day(DAY, now=_NOW)
    assert store.files == {}


def _pin_market_window(monkeypatch) -> None:
    pinned = Settings(ib_before_market=time(9, 30), ib_after_market=time(18, 0))
    monkeypatch.setattr(ib_ingest, "get_settings", lambda: pinned)


def test_ingest_refuses_future_and_open_market(monkeypatch, store):
    _pin_market_window(monkeypatch)
    _download(monkeypatch, GOOD)
    with pytest.raises(MarketStillOpen):
        fa.ingest_activity_day(date(2026, 6, 11), now=_NOW)
    early = _NOW.replace(hour=12)
    with pytest.raises(MarketStillOpen):
        fa.ingest_activity_day(date(2026, 6, 10), now=early)
    assert store.files == {}


def test_activity_window_allows_outside_market_hours(monkeypatch, store):
    """09:29 and 18:00 ingest; 09:30 and 17:59 do not. A past day still downloads."""
    _pin_market_window(monkeypatch)
    calls: list[date] = []

    def down(day):
        calls.append(day)
        return GOOD

    monkeypatch.setattr(fa, "download_activity_day", down)
    et = ZoneInfo("America/New_York")

    with pytest.raises(MarketStillOpen):
        fa.ingest_activity_day(DAY, now=datetime(2026, 6, 9, 9, 30, tzinfo=et))
    with pytest.raises(MarketStillOpen):
        fa.ingest_activity_day(DAY, now=datetime(2026, 6, 9, 17, 59, tzinfo=et))
    assert calls == []
    assert store.files == {}

    fa.ingest_activity_day(DAY, now=datetime(2026, 6, 9, 9, 29, tzinfo=et))
    fa.ingest_activity_day(DAY, now=datetime(2026, 6, 9, 18, 0, tzinfo=et))
    assert calls == [DAY, DAY]

    with pytest.raises(IngestFailed):
        fa.ingest_activity_day(date(2026, 6, 8), now=datetime(2026, 6, 9, 10, 0, tzinfo=et))
    assert calls[-1] == date(2026, 6, 8)


def test_gap_fill_retries_days_whose_fetch_failed(monkeypatch, store):
    """Fri 6/5 archived; every fetch fails, so no file is written and the
    next session's gap fill lists the same days again."""
    today = date(2026, 6, 10)
    store.files["activity/2026-06/ib_activity_20260605.xml"] = b"x"

    def down(day, *, now=None):
        raise FlexUnavailable("down")

    monkeypatch.setattr(fa, "ingest_activity_day", down)
    expected = [date(2026, 6, 8), date(2026, 6, 9), today]
    assert sched._ingest_days(today, archived=fa.archived_activity_days) == expected
    asyncio.run(sched._ingest_activity_window(today))  # per-day try/except: must not raise
    assert sched._ingest_days(today, archived=fa.archived_activity_days) == expected


def test_failed_day_behind_a_later_success_is_retried(monkeypatch, store):
    """Fri 6/5 and Tue 6/9 archived, Mon 6/8 failed earlier: 6/8 sits behind
    the newest archived day, so only the backstop brings it back."""
    today = date(2026, 6, 10)
    store.files["activity/2026-06/ib_activity_20260605.xml"] = b"x"
    store.files["activity/2026-06/ib_activity_20260609.xml"] = b"x"
    asked = []
    monkeypatch.setattr(fa, "ingest_activity_day", lambda day, *, now=None: asked.append(day))
    asyncio.run(sched._ingest_activity_window(today))
    assert asked == [date(2026, 6, 8), today]


def test_run_scheduled_activity_pass_is_gated(monkeypatch):
    calls = []

    async def fake_window(today):
        calls.append(today)

    monkeypatch.setattr(sched, "_ingest_activity_window", fake_window)
    monkeypatch.setattr(sched, "IB_INGEST_ENABLED", False)
    monkeypatch.setattr(sched, "PTA_SCHEDULER_ENABLED", False)
    monkeypatch.setattr(sched, "IB_DIFFERENCE_ENABLED", False)
    monkeypatch.setattr(sched, "ALLOCATION_INGEST_ENABLED", True)
    asyncio.run(sched._run_scheduled())
    assert len(calls) == 1
    monkeypatch.setattr(sched, "ALLOCATION_INGEST_ENABLED", False)
    asyncio.run(sched._run_scheduled())
    assert len(calls) == 1
