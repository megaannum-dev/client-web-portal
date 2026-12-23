"""IB Flex data — two interchangeable fetch transports (mirrors ``storage_backend``).

The externally-populated SFTP drop directory is deprecated. Statements now
live in the app's own filesystem storage (``Bucket.IB_FLEX``), written there
by a scheduled ingest job — reconciliation just reads them back through the
same storage seam (``StoredFetcher``). ``LiveFetcher`` talks to the real Flex
Web Service via ``ib_async`` directly, bypassing storage, and is the explicit
opt-in transport.

Active implementation is chosen by ``settings.ib_flex_transport``
(``"stored"`` | ``"live"``).
"""

from __future__ import annotations

import contextlib
import logging
import os
import socket
import threading
import time
import xml.etree.ElementTree as ET
from datetime import date, datetime
from functools import lru_cache
from io import BytesIO
from typing import Iterator, NamedTuple, Protocol
from urllib.error import URLError
from urllib.parse import urlparse, urlunparse
from urllib.request import urlopen
from zoneinfo import ZoneInfo

from app.core import flex_import
from app.core.config import get_settings
from app.core.storage import Bucket, get_storage

logger = logging.getLogger(__name__)

_DATE_LEN = len("YYYYMMDD")
_FLEX_ENV_LOCK = threading.Lock()
_RATE_LIMIT_LOCK = threading.Lock()
_rate_limited_until: float = 0.0
# IB Flex Web Service transient / rate-limit error codes that pause pulls for 10m:
# 1018: Too many requests
# 1019: Statement generation in progress
# 1021: Statement could not be retrieved at this time
# 1025: Too many failed attempts
_IB_COOLDOWN_ERROR_CODES = frozenset({"1018", "1019", "1021", "1025"})


def _is_cooldown_error_code(value: str) -> bool:
    return value in _IB_COOLDOWN_ERROR_CODES or any(
        value.startswith(f"{code}:") for code in _IB_COOLDOWN_ERROR_CODES
    )


class FlexRows(NamedTuple):
    orders: list[dict[str, str]]  # levelOfDetail == ORDER
    fills: list[dict[str, str]]  # levelOfDetail == EXECUTION


class FlexUnavailable(RuntimeError):
    """Flex could not be read: unconfigured, unreachable, or malformed."""


class FlexRateLimited(FlexUnavailable):
    """IB Flex Web Service returned a cooldown error code (1018, 1019, 1021, 1025)."""

    def __init__(self, message: str, *, retry_after_seconds: float | None = None) -> None:
        super().__init__(message)
        self.retry_after_seconds = retry_after_seconds


def rate_limit_remaining_seconds(now_mono: float | None = None) -> float:
    """Seconds remaining in the global IB Flex 1018 cooldown (0.0 when clear)."""
    now = time.monotonic() if now_mono is None else now_mono
    with _RATE_LIMIT_LOCK:
        return max(0.0, _rate_limited_until - now)


def _trigger_rate_limit_cooldown(
    cooldown_seconds: int | None = None,
    now_mono: float | None = None,
) -> float:
    """Start or extend the global IB Flex 1018 cooldown (default 10 minutes)."""
    global _rate_limited_until
    if cooldown_seconds is None:
        cooldown_seconds = getattr(get_settings(), "ib_flex_rate_limit_cooldown_seconds", 600)
    now = time.monotonic() if now_mono is None else now_mono
    cooldown = max(0.0, float(cooldown_seconds))
    with _RATE_LIMIT_LOCK:
        _rate_limited_until = max(_rate_limited_until, now + cooldown)
        return max(0.0, _rate_limited_until - now)


def reset_rate_limit_cooldown() -> None:
    """Clear the global IB Flex 1018 cooldown (primarily for tests)."""
    global _rate_limited_until
    with _RATE_LIMIT_LOCK:
        _rate_limited_until = 0.0


class FlexFetcher(Protocol):
    def days(self) -> list[date]: ...
    def fetch(self, day: date) -> FlexRows: ...


class StoredFetcher:
    """Reads statements from the app's own filesystem storage
    (``Bucket.IB_FLEX``), written there by a scheduled ingest job.
    Read-only, never writes."""

    def __init__(self) -> None:
        self._storage = get_storage(Bucket.IB_FLEX)

    def days(self) -> list[date]:
        """Days IB delivered a statement that actually CONTAINS trade records.

        A present-but-empty statement is deliberately not listed. The file
        being on disk only means the ingest ran; on a day nothing traded IB
        still returns a well-formed envelope with an empty <TradeConfirms>
        body, and listing those made the caller offer -- and default to --
        days it renders nothing for. 26 of 41 archived days were empty when
        this changed, the newest among them, so the reconciliation view's
        default landed on a blank day every time.

        Consequence, accepted deliberately: reconciliation's `covered` set
        (service.build_view) is built from this list, so an empty statement
        no longer counts as IB covering that day -- rows other sources have
        on it stop being reported as missing-on-IB. Checked against live
        data when this changed: no IB-empty day carried any CRM or PC row
        (compared in ET, which is the grain PcSource.days uses), so nothing
        that was actually being reported is suppressed. fetch() still tells
        the two apart -- empty rows vs FlexUnavailable -- which is where
        that distinction belongs.

        ponytail: parses every archived file on every call (44ms for 41
        files, growing by one per trading day). Reuses fetch() rather than
        sniffing bytes so "has records" has exactly one definition and
        cannot drift from the parser. Cache or index it if it ever bites.
        """
        found: set[date] = set()
        for stored in self._storage.list("trade-confirm"):
            stem = stored.filename.rsplit(".", 1)[0]  # "ib_trades_YYYYMMDD"
            digits = stem[-_DATE_LEN:]
            if not (digits.isdigit() and len(digits) == _DATE_LEN):
                continue
            day = date(int(digits[:4]), int(digits[4:6]), int(digits[6:8]))
            try:
                rows = self.fetch(day)
            except Exception:
                # One unreadable file must not take the whole listing down;
                # it is unrenderable anyway, so drop it and say so loudly.
                logger.warning("IB statement for %s is unreadable; skipping", day, exc_info=True)
                continue
            if rows.orders or rows.fills:
                found.add(day)
        return sorted(found, reverse=True)

    def fetch_with_type(self, day: date) -> tuple[str, FlexRows]:
        """Validate and parse the archived statement for `day`, returning its
        detected type (`"TCF"` or `"AF"`) alongside its rows."""
        key = f"trade-confirm/{day:%Y-%m}/ib_trades_{day:%Y%m%d}.xml"
        try:
            handle = self._storage.open(key)
        except FileNotFoundError as exc:
            raise FlexUnavailable(f"no stored IB statement for {day:%Y-%m-%d}") from exc
        with handle:
            raw = handle.read()
        try:
            file_type, _headers = flex_import.validate_trade_xml(raw)
        except ValueError as exc:
            raise FlexUnavailable(
                f"invalid stored IB statement for {day:%Y-%m-%d}: {exc}"
            ) from exc
        orders, trades, _summaries, _counts, _o, _t, _s = flex_import.parse(
            BytesIO(raw), file_type
        )
        return file_type, FlexRows(orders=orders, fills=trades)  # type: ignore[arg-type]

    def fetch(self, day: date) -> FlexRows:
        """A present file that parses to zero rows means "IB delivered a
        statement showing no trades" -- that case returns FlexRows([], []).
        A missing file means "IB never delivered a statement for this day
        at all" -- a completely different fact, which must not collapse
        into the same empty result. It raises FlexUnavailable instead, so
        callers (reconciliation) can tell "nothing happened" apart from
        "we don't know what happened"."""
        return self.fetch_with_type(day)[1]


class LiveFetcher:
    """Flex Web Service via ``ib_async``. Not exercisable without a token."""

    def __init__(self, token: str | None, query_id: str | None, cache_ttl_seconds: int) -> None:
        self._token = token
        self._query_id = query_id
        self._ttl = cache_ttl_seconds

    def _require_config(self) -> tuple[str, str]:
        if not self._token or not self._query_id:
            raise FlexUnavailable(
                "ib_flex_token/ib_flex_query_id are not configured — Flex Web Service unavailable"
            )
        return self._token, self._query_id

    def _statement_rows(self, topic: str, day: date | None = None) -> list[dict[str, str]]:
        """Rows for one topic. ``day`` asks the service for exactly that date;
        ``None`` leaves the range to the saved Flex query's own period."""
        token, query_id = self._require_config()
        try:
            from ib_async import FlexReport  # lazy: keep ib_async off the default stored path
        except ImportError as exc:
            raise FlexUnavailable(
                "ib_async is not installed — required for ib_flex_transport=live"
            ) from exc

        try:
            report = _cached_flex_report(FlexReport, token, query_id, self._ttl, day)
            # extract() yields ib_async DynamicObjects; the rest of the pipeline
            # (and StoredFetcher) speaks plain str dicts. parseNumbers=False keeps
            # every value a string, so vars() is the whole conversion.
            return [dict(vars(row)) for row in report.extract(topic, parseNumbers=False)]
        except FlexUnavailable:
            raise
        except Exception as exc:
            raise FlexUnavailable(f"Flex Web Service request failed: {exc}") from exc

    def days(self) -> list[date]:
        rows = self._statement_rows("Order")
        found = {row["tradeDate"] for row in rows if row.get("tradeDate")}
        return sorted((date.fromisoformat(d) for d in found), reverse=True)

    def fetch(self, day: date) -> FlexRows:
        day_str = f"{day:%Y%m%d}"
        # Filtered as well as date-ranged: the range is what makes an old day
        # reachable at all, the filter is what keeps a wider-than-asked
        # statement (a query whose own period overrides fd/td) honest.
        orders = [r for r in self._statement_rows("Order", day) if r.get("tradeDate") == day_str]
        fills = [
            r for r in self._statement_rows("TradeConfirm", day) if r.get("tradeDate") == day_str
        ]
        return FlexRows(orders=orders, fills=fills)


@contextlib.contextmanager
def _flex_date_range(day: date | None) -> Iterator[None]:
    """Ask the Flex Web Service for one specific date.

    ``FlexReport.download()`` only sends ``t=``/``q=``/``v=3`` — no from/to
    date. But it builds its URL as ``IB_FLEXREPORT_URL`` (env, default
    ``FLEXREPORT_URL``) + those params by plain string concatenation, so an
    ``fd=``/``td=``/``&`` prefix stuffed into that env var rides along.
    """
    # Today keeps the default Flex URL. An explicit same-day fd/td often
    # comes back as IB 1001; the query's saved period still downloads.
    # New York date, same clock as the ingest.
    if day is None or day == datetime.now(ZoneInfo("America/New_York")).date():
        yield
        return

    key = "IB_FLEXREPORT_URL"
    with _FLEX_ENV_LOCK:
        previous = os.environ.get(key)
        if previous is None:
            from ib_async.flexreport import FLEXREPORT_URL

            base = FLEXREPORT_URL
        else:
            base = previous
        os.environ[key] = f"{base}fd={day:%Y%m%d}&td={day:%Y%m%d}&"
        try:
            yield
        finally:
            if previous is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = previous


_DEPRECATED_FLEX_HOSTS = frozenset({"gdcdyn.interactivebrokers.com"})


def _rewrite_url_host(url: str, target_netloc: str) -> str:
    """Return ``url`` with its netloc replaced by ``target_netloc``."""
    parsed = urlparse(url)
    if not target_netloc or parsed.netloc == target_netloc:
        return url
    return urlunparse(parsed._replace(netloc=target_netloc))


def _download_with_host_fallback(report: object, token: str, query_id: str) -> None:
    """Two-step IB Flex download that handles deprecated/unresolvable ``<Url>`` hosts.

    IB's ``SendRequest`` on ``ndcdyn.interactivebrokers.com`` still returns
    ``<Url>https://gdcdyn.interactivebrokers.com/AccountManagement/FlexWebService/GetStatement</Url>``
    in its XML response, which fails DNS resolution (``socket.gaierror``) when
    ``ib_async.FlexReport.download`` calls ``urlopen`` verbatim. Rewriting the
    host to match the working ``SendRequest`` host (and falling back to it on
    DNS errors for any other host) retrieves the statement reliably.
    """
    from ib_async.flexreport import FlexError

    remaining = rate_limit_remaining_seconds()
    if remaining > 0:
        raise FlexRateLimited(
            f"IB Flex rate-limit cooldown active ({int(remaining)}s remaining)",
            retry_after_seconds=remaining,
        )

    settings = get_settings()
    timeout = getattr(settings, "ib_flex_http_timeout_seconds", 30)
    max_poll_attempts = getattr(settings, "ib_flex_max_poll_attempts", 60)

    send_base = report.get_url()  # type: ignore[attr-defined]
    send_host = urlparse(send_base).netloc
    send_url = f"{send_base}t={token}&q={query_id}&v=3"

    resp = urlopen(send_url, timeout=timeout)
    root = ET.fromstring(resp.read())
    status_el = root.find("Status")
    if status_el is not None and status_el.text == "Success":
        ref_el = root.find("ReferenceCode")
        url_el = root.find("Url")
        if ref_el is None or not ref_el.text or url_el is None or not url_el.text:
            raise FlexError("SendRequest succeeded but ReferenceCode/Url is missing")
        code = ref_el.text
        get_base = url_el.text
        logger.info("IB Flex statement is being prepared (ref=%s)...", code)
    else:
        err_code = (root.findtext("ErrorCode") or "").strip()
        err_msg = (root.findtext("ErrorMessage") or "").strip()
        if _is_cooldown_error_code(err_code):
            cooldown = _trigger_rate_limit_cooldown()
            logger.warning(
                "IB Flex SendRequest hit cooldown error (%s); pausing Flex pulls for %ds: %s",
                err_code,
                int(cooldown),
                err_msg,
            )
            raise FlexRateLimited(f"{err_code}: {err_msg}", retry_after_seconds=cooldown)
        raise FlexError(f"{err_code}: {err_msg}")

    fallback_base = _rewrite_url_host(get_base, send_host)
    if urlparse(get_base).netloc.lower() in _DEPRECATED_FLEX_HOSTS and fallback_base != get_base:
        logger.info(
            "IB Flex GetStatement host %s is deprecated; using %s",
            urlparse(get_base).netloc,
            send_host,
        )
        get_base = fallback_base

    for attempt in range(max_poll_attempts):
        time.sleep(1)
        get_url = f"{get_base}?q={code}&t={token}&v=3"
        try:
            resp = urlopen(get_url, timeout=timeout)
        except URLError as exc:
            if isinstance(exc.reason, socket.gaierror) and get_base != fallback_base:
                logger.warning(
                    "IB Flex GetStatement host %s failed DNS lookup; falling back to %s",
                    urlparse(get_base).netloc,
                    send_host,
                )
                get_base = fallback_base
                resp = urlopen(f"{get_base}?q={code}&t={token}&v=3", timeout=timeout)
            else:
                raise
        data = resp.read()
        stmt_root = ET.fromstring(data)
        stmt_status = (stmt_root.findtext("Status") or "").strip()
        if stmt_status == "Fail":
            err_code = (stmt_root.findtext("ErrorCode") or "").strip()
            err_msg = (stmt_root.findtext("ErrorMessage") or "").strip()
            if _is_cooldown_error_code(err_code):
                cooldown = _trigger_rate_limit_cooldown()
                logger.warning(
                    "IB Flex GetStatement hit cooldown error (%s); pausing Flex pulls for %ds: %s",
                    err_code,
                    int(cooldown),
                    err_msg,
                )
                raise FlexRateLimited(f"{err_code}: {err_msg}", retry_after_seconds=cooldown)
            if err_msg.startswith("Statement generation in progress"):
                logger.info(
                    "IB Flex statement still generating (attempt %d/%d)...",
                    attempt + 1,
                    max_poll_attempts,
                )
                continue
            raise FlexError(f"{err_code}: {err_msg}")
        if len(stmt_root) and stmt_root[0].tag == "code":
            msg = (stmt_root[0].text or "").strip()
            if _is_cooldown_error_code(msg):
                cooldown = _trigger_rate_limit_cooldown()
                logger.warning(
                    "IB Flex GetStatement hit cooldown error (%s); pausing Flex pulls for %ds",
                    msg,
                    int(cooldown),
                )
                raise FlexRateLimited(msg, retry_after_seconds=cooldown)
            if msg.startswith("Statement generation in progress"):
                logger.info(
                    "IB Flex statement still generating (attempt %d/%d)...",
                    attempt + 1,
                    max_poll_attempts,
                )
                continue
            raise FlexError(msg)
        report.data = data  # type: ignore[attr-defined]
        report.root = stmt_root  # type: ignore[attr-defined]
        break
    else:
        raise FlexError("IB Flex statement generation timed out")
    logger.info("IB Flex statement retrieved.")


# ponytail: bucket-keyed lru_cache is the whole cache; upgrade to real TTL/LRU
# eviction if this ever grows past a handful of (token, query, day, bucket) keys.
@lru_cache(maxsize=32)
def _download_flex_report(  # type: ignore[no-untyped-def]
    flex_report_cls: type, token: str, query_id: str, day: date | None, _bucket: int
):
    with _flex_date_range(day):
        if hasattr(flex_report_cls, "download") and hasattr(flex_report_cls, "get_url"):
            report = flex_report_cls()
            _download_with_host_fallback(report, token, query_id)
            return report
        return flex_report_cls(token, query_id)


def _cached_flex_report(  # type: ignore[no-untyped-def]
    flex_report_cls: type,
    token: str,
    query_id: str,
    ttl_seconds: int,
    day: date | None = None,
):
    bucket = int(time.time() // ttl_seconds) if ttl_seconds > 0 else 0
    return _download_flex_report(flex_report_cls, token, query_id, day, bucket)


def download_day(
    day: date,
    query_id_setting: str = "ib_flex_query_id",
    *,
    query_id_override: str | None = None,
) -> object:  # -> ib_async.FlexReport, but ib_async is optional
    """Fetch the raw Flex report for exactly one day (`FlexReport.data` holds
    the raw response bytes). Used by the scheduled ingest job, which stores
    that raw payload verbatim -- see app.core.ib_ingest.ingest_day.

    Bypasses the TTL cache entirely: `_cached_flex_report` collapses its
    bucket to a constant 0 when `ttl_seconds` is 0, which caches the report
    FOREVER for a given day rather than skipping the cache -- the opposite
    of what a retry needs. `lru_cache` never caches an exception (a hard
    failure already re-downloads on retry), but a successful-but-empty
    report (a real, valid response on a no-trade day) would otherwise be
    pinned for up to `ib_flex_cache_ttl_seconds`, making any retry inside
    that window a guaranteed no-op. So this calls the undecorated function
    directly -- reusing its body (and `_flex_date_range` inside it), just
    skipping the `lru_cache` wrapper -- to guarantee a fresh download.
    """
    settings = get_settings()
    # query_id_setting lets the Activity Flex (ib_flex_activity_query_id) reuse this path.
    token = settings.ib_flex_token
    query_id = query_id_override or getattr(settings, query_id_setting)
    if not token or not query_id:
        source = "query_id_override" if query_id_override is not None else query_id_setting
        raise FlexUnavailable(
            f"ib_flex_token/{source} are not configured — Flex Web Service unavailable"
        )
    try:
        from ib_async import FlexReport  # lazy: keep ib_async off the default stored path
    except ImportError as exc:
        raise FlexUnavailable(
            "ib_async is not installed — required for ib_flex_transport=live"
        ) from exc

    remaining = rate_limit_remaining_seconds()
    if remaining > 0:
        raise FlexRateLimited(
            f"IB Flex rate-limit cooldown active ({int(remaining)}s remaining)",
            retry_after_seconds=remaining,
        )

    try:
        return _download_flex_report.__wrapped__(FlexReport, token, query_id, day, 0)
    except FlexUnavailable:
        raise
    except Exception as exc:
        raise FlexUnavailable(f"Flex Web Service request failed: {exc}") from exc


def get_fetcher() -> FlexFetcher:
    """Selects the active transport by ``settings.ib_flex_transport``."""
    settings = get_settings()
    if settings.ib_flex_transport == "live":
        return LiveFetcher(
            settings.ib_flex_token, settings.ib_flex_query_id, settings.ib_flex_cache_ttl_seconds
        )
    return StoredFetcher()
