"""LiveFetcher asks the Flex Web Service for one specific date."""

from __future__ import annotations

import os
from datetime import date

import pytest

from app.core import flex_query

BASE = "https://example.test/flex?"


@pytest.fixture(autouse=True)
def _reset_rate_limit():
    flex_query.reset_rate_limit_cooldown()
    yield
    flex_query.reset_rate_limit_cooldown()


def _row(**fields: str) -> object:
    """Stand-in for ib_async.objects.DynamicObject: attributes, no mapping API."""
    obj = type("Order", (), {})()
    obj.__dict__.update(fields)
    return obj


class FakeReport:
    """Captures the URL ib_async would have built at download time."""

    calls: list[str] = []

    def __init__(self, token: str, query_id: str) -> None:
        FakeReport.calls.append(f"{os.environ['IB_FLEXREPORT_URL']}t={token}&q={query_id}&v=3")

    def extract(self, topic: str, parseNumbers: bool = True) -> list[object]:
        # ib_async hands back DynamicObjects, not dicts — that is what broke prod.
        return [_row(tradeDate="20260914"), _row(tradeDate="20260915")]


def _fetcher(monkeypatch) -> flex_query.LiveFetcher:
    monkeypatch.setenv("IB_FLEXREPORT_URL", BASE)
    monkeypatch.setattr(
        flex_query, "_download_flex_report", _uncached(flex_query._download_flex_report)
    )
    FakeReport.calls = []
    return flex_query.LiveFetcher("tok", "qid", 900)


def _uncached(cached):  # each test gets a cold cache
    return cached.__wrapped__


def test_fetch_sends_date_range_and_filters(monkeypatch) -> None:
    fetcher = _fetcher(monkeypatch)
    monkeypatch.setitem(__import__("sys").modules, "ib_async", _stub_module(FakeReport))

    rows = fetcher.fetch(date(2026, 9, 15))

    assert all("fd=20260915&td=20260915&" in url for url in FakeReport.calls)
    assert [r["tradeDate"] for r in rows.orders] == ["20260915"]
    assert [r["tradeDate"] for r in rows.fills] == ["20260915"]
    assert os.environ["IB_FLEXREPORT_URL"] == BASE  # restored


def test_days_sends_no_date_range(monkeypatch) -> None:
    fetcher = _fetcher(monkeypatch)
    monkeypatch.setitem(__import__("sys").modules, "ib_async", _stub_module(FakeReport))

    days = fetcher.days()

    assert FakeReport.calls == [f"{BASE}t=tok&q=qid&v=3"]
    assert days == [date(2026, 9, 15), date(2026, 9, 14)]


def test_cache_is_per_day(monkeypatch) -> None:
    flex_query._download_flex_report.cache_clear()
    monkeypatch.setenv("IB_FLEXREPORT_URL", BASE)
    monkeypatch.setitem(__import__("sys").modules, "ib_async", _stub_module(FakeReport))
    FakeReport.calls = []
    fetcher = flex_query.LiveFetcher("tok", "qid", 900)

    fetcher.fetch(date(2026, 9, 15))  # Order + TradeConfirm share one download
    fetcher.fetch(date(2026, 9, 14))

    assert len(FakeReport.calls) == 2
    flex_query._download_flex_report.cache_clear()


def _stub_module(report_cls):
    import types

    mod = types.ModuleType("ib_async")
    mod.FlexReport = report_cls
    return mod


def test_download_rewrites_deprecated_gdcdyn_host(monkeypatch) -> None:
    """SendRequest on ndcdyn returning <Url>https://gdcdyn.../GetStatement rewrites to ndcdyn."""
    import io
    import types
    from urllib.parse import urlparse

    class StubFlexReport:
        def __init__(self, token=None, query_id=None) -> None:
            self.data = b""
            self.root = None

        def get_url(self) -> str:
            return "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest?"

        def download(self, token, query_id) -> None:
            raise AssertionError("should use _download_with_host_fallback")

    seen_urls: list[str] = []

    def fake_urlopen(url: str, timeout=None):
        seen_urls.append(url)
        if "SendRequest" in url:
            body = (
                b"<FlexStatementResponse>"
                b"<Status>Success</Status>"
                b"<ReferenceCode>REF123</ReferenceCode>"
                b"<Url>https://gdcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>"
                b"</FlexStatementResponse>"
            )
            return io.BytesIO(body)
        return io.BytesIO(b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>")

    monkeypatch.setattr(flex_query, "urlopen", fake_urlopen)
    monkeypatch.setattr(flex_query.time, "sleep", lambda _s: None)
    flex_mod = types.ModuleType("ib_async.flexreport")
    flex_mod.FlexError = RuntimeError
    monkeypatch.setitem(__import__("sys").modules, "ib_async.flexreport", flex_mod)

    report = flex_query._download_flex_report.__wrapped__(StubFlexReport, "tok", "qid", None, 0)

    assert len(seen_urls) == 2
    assert urlparse(seen_urls[1]).netloc == "ndcdyn.interactivebrokers.com"
    assert "GetStatement?q=REF123&t=tok&v=3" in seen_urls[1]
    assert report.data == b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>"


def test_download_falls_back_to_send_host_on_dns_error(monkeypatch) -> None:
    """If IB returns another unresolvable GetStatement host, fall back to the SendRequest host."""
    import io
    import socket
    import types
    from urllib.error import URLError
    from urllib.parse import urlparse

    class StubFlexReport:
        def __init__(self, token=None, query_id=None) -> None:
            self.data = b""
            self.root = None

        def get_url(self) -> str:
            return "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest?"

        def download(self, token, query_id) -> None:
            raise AssertionError("should use _download_with_host_fallback")

    seen_urls: list[str] = []

    def fake_urlopen(url: str, timeout=None):
        seen_urls.append(url)
        if "SendRequest" in url:
            body = (
                b"<FlexStatementResponse>"
                b"<Status>Success</Status>"
                b"<ReferenceCode>REF456</ReferenceCode>"
                b"<Url>https://badhost.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>"
                b"</FlexStatementResponse>"
            )
            return io.BytesIO(body)
        if urlparse(url).netloc == "badhost.interactivebrokers.com":
            raise URLError(socket.gaierror(-2, "Name or service not known"))
        return io.BytesIO(b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>")

    monkeypatch.setattr(flex_query, "urlopen", fake_urlopen)
    monkeypatch.setattr(flex_query.time, "sleep", lambda _s: None)
    flex_mod = types.ModuleType("ib_async.flexreport")
    flex_mod.FlexError = RuntimeError
    monkeypatch.setitem(__import__("sys").modules, "ib_async.flexreport", flex_mod)

    report = flex_query._download_flex_report.__wrapped__(StubFlexReport, "tok", "qid", None, 0)

    assert [urlparse(u).netloc for u in seen_urls] == [
        "ndcdyn.interactivebrokers.com",
        "badhost.interactivebrokers.com",
        "ndcdyn.interactivebrokers.com",
    ]
    assert report.data == b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>"


@pytest.mark.parametrize("error_code", ["1018", "1019", "1021", "1025"])
def test_getstatement_cooldown_codes_trigger_10min_cooldown(monkeypatch, error_code: str) -> None:
    """ErrorCodes 1018/1019/1021/1025 on /GetStatement raise FlexRateLimited and block for 600s."""
    import io
    import types

    class StubFlexReport:
        def __init__(self, token=None, query_id=None) -> None:
            self.data = b""
            self.root = None

        def get_url(self) -> str:
            return "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest?"

        def download(self, token, query_id) -> None:
            raise AssertionError("should use _download_with_host_fallback")

    clock = [1000.0]
    monkeypatch.setattr(flex_query.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(flex_query.time, "sleep", lambda _s: None)
    flex_mod = types.ModuleType("ib_async.flexreport")
    flex_mod.FlexError = RuntimeError
    monkeypatch.setitem(__import__("sys").modules, "ib_async.flexreport", flex_mod)

    seen_urls: list[str] = []
    return_error = [True]

    def fake_urlopen(url: str, timeout=None):
        seen_urls.append(url)
        if "SendRequest" in url:
            return io.BytesIO(
                b"<FlexStatementResponse>"
                b"<Status>Success</Status>"
                b"<ReferenceCode>REF1018</ReferenceCode>"
                b"<Url>https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>"
                b"</FlexStatementResponse>"
            )
        if return_error[0]:
            return io.BytesIO(
                (
                    "<FlexStatementResponse>"
                    "<Status>Fail</Status>"
                    f"<ErrorCode>{error_code}</ErrorCode>"
                    "<ErrorMessage>Transient / rate-limit error.</ErrorMessage>"
                    "</FlexStatementResponse>"
                ).encode()
            )
        return io.BytesIO(b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>")

    monkeypatch.setattr(flex_query, "urlopen", fake_urlopen)

    with pytest.raises(flex_query.FlexRateLimited) as exc_info:
        flex_query._download_flex_report.__wrapped__(StubFlexReport, "tok", "qid", None, 0)
    assert exc_info.value.retry_after_seconds == pytest.approx(600.0)
    assert len(seen_urls) == 2

    # 9m59s later: still in cooldown -> raises immediately with zero HTTP calls.
    clock[0] = 1599.0
    with pytest.raises(flex_query.FlexRateLimited):
        flex_query._download_flex_report.__wrapped__(StubFlexReport, "tok", "qid", None, 0)
    assert len(seen_urls) == 2

    # Exactly 10m later: cooldown expired -> resumes and succeeds.
    clock[0] = 1600.0
    return_error[0] = False
    report = flex_query._download_flex_report.__wrapped__(StubFlexReport, "tok", "qid", None, 0)
    assert len(seen_urls) == 4
    assert report.data == b"<FlexQueryResponse><FlexStatements/></FlexQueryResponse>"


@pytest.mark.parametrize("error_code", ["1018", "1019", "1021", "1025"])
def test_sendrequest_cooldown_codes_trigger_10min_cooldown(monkeypatch, error_code: str) -> None:
    """ErrorCodes 1018/1019/1021/1025 on /SendRequest also trigger the 600s cooldown."""
    import io
    import types

    class StubFlexReport:
        def __init__(self, token=None, query_id=None) -> None:
            self.data = b""
            self.root = None

        def get_url(self) -> str:
            return "https://ndcdyn.interactivebrokers.com/AccountManagement/FlexWebService/SendRequest?"

        def download(self, token, query_id) -> None:
            raise AssertionError("should use _download_with_host_fallback")

    clock = [2000.0]
    monkeypatch.setattr(flex_query.time, "monotonic", lambda: clock[0])
    flex_mod = types.ModuleType("ib_async.flexreport")
    flex_mod.FlexError = RuntimeError
    monkeypatch.setitem(__import__("sys").modules, "ib_async.flexreport", flex_mod)

    def fake_urlopen(url: str, timeout=None):
        return io.BytesIO(
            (
                "<FlexStatementResponse>"
                "<Status>Fail</Status>"
                f"<ErrorCode>{error_code}</ErrorCode>"
                "<ErrorMessage>Transient / rate-limit error.</ErrorMessage>"
                "</FlexStatementResponse>"
            ).encode()
        )

    monkeypatch.setattr(flex_query, "urlopen", fake_urlopen)

    with pytest.raises(flex_query.FlexRateLimited):
        flex_query._download_flex_report.__wrapped__(StubFlexReport, "tok", "qid", None, 0)
    assert flex_query.rate_limit_remaining_seconds(now_mono=2000.0) == pytest.approx(600.0)
