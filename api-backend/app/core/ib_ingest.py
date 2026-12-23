"""Daily IB Flex ingest: download -> validate in memory -> load DB -> archive raw XML.

Ordering is load-bearing (each step's comment says why): parse and verify
BEFORE writing anything, write the canonical storage key LAST. The Flex Web
Service answers HTTP 200 even for a bad token / unpermitted query --
`<FlexStatementResponse><Status>Fail</Status>...` -- and if that payload ever
reached the canonical key it would sit there forever and get served to
reconciliation (`app.core.flex_query.StoredFetcher`) every day after. A failed
ingest must leave the previous good file untouched.

Lives in app/core/ rather than app/libs/: it has no repository layer and
no HTTP surface of its own -- the scheduler calls ingest_day() directly, and
nothing else does. It imports only from app.core, which is what made the
feature-package wrapper it used to sit in pure overhead.
"""

from __future__ import annotations

import hashlib
import logging
from datetime import date, datetime
from io import BytesIO
from zoneinfo import ZoneInfo

from app.core import flex_import
from app.core.config import get_settings
from app.core.flex_query import download_day
from app.core.storage import Bucket, get_storage

logger = logging.getLogger(__name__)

_MARKET_TZ = ZoneInfo("America/New_York")


class MarketStillOpen(RuntimeError):
    """`day` is in the future, or it is today and the ET clock is inside market hours.

    Market hours are the half-open window [ib_before_market, ib_after_market).
    """


class IngestFailed(RuntimeError):
    """The Flex response was not a usable statement for `day`."""


def session_in_progress(now: datetime) -> bool:
    """True when `now`'s clock time is inside [ib_before_market, ib_after_market).

    Callers compare `now` in Eastern Time. The open instant is inside the
    window; the close instant is not, so ingest is allowed at ib_after_market.
    """
    settings = get_settings()
    return settings.ib_before_market <= now.time() < settings.ib_after_market


def trade_session_not_closed(day: date, now_et: datetime) -> bool:
    """True when `day` is in the future, or it is today before `ib_after_market` ET."""
    return day > now_et.date() or (
        day == now_et.date() and now_et.time() < get_settings().ib_after_market
    )


def _parse_when_generated_et(value: str | None) -> datetime | None:
    raw = (value or "").strip()
    if not raw:
        return None
    for fmt in ("%Y%m%d;%H%M%S", "%Y-%m-%d;%H%M%S"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=_MARKET_TZ)
        except ValueError:
            continue
    return None


def archived_days() -> list[date]:
    """Every day ingest_day has archived a statement FILE for, empty or not.

    Deliberately not `StoredFetcher().days()`: that answers "which days have
    trades to show" and drops empty statements. Callers here ask "has this
    day been fetched" (the scheduler's gap fill) or "how far has the source
    reached" (PTA's anchor), which the file itself answers -- an empty
    statement is still a delivered one. Filename parse only, no XML read;
    lives beside ingest_day because it reads back the key ingest_day writes.
    """
    found: list[date] = []
    for stored in get_storage(Bucket.IB_FLEX).list("trade-confirm"):
        digits = stored.filename.rsplit(".", 1)[0][-8:]  # "ib_trades_YYYYMMDD"
        if digits.isdigit() and len(digits) == 8:
            found.append(date(int(digits[:4]), int(digits[4:6]), int(digits[6:8])))
    return found


def _is_fail_envelope(raw: bytes) -> bool:
    """Detect the Flex Web Service's HTTP-200 failure envelope.

    `flex_import.detect_type` only recognizes `<FlexQueryResponse type=...>` and
    raises a generic "not a Flex export" SystemExit on anything else --
    including a Fail envelope. Check for it explicitly first so a bad
    token/query id fails with a clear, catchable error instead of falling
    through to that generic message (or, worse, an empty-but-"successful"
    parse if the shape ever changes).
    """
    head = raw[:512]
    return b"<FlexStatementResponse" in head and b"<Status>Fail" in head


def validate_trade_payload(
    day: date,
    raw: bytes,
    *,
    now_et: datetime | None = None,
) -> tuple[str, list[dict[str, object]], list[dict[str, object]], list[dict[str, object]]]:
    """Validate raw Flex trade XML bytes for `day` and return parsed buckets.

    Rejects HTTP-200 Fail envelopes, malformed XML, non-trade/NAV-only XML,
    mismatched statement `toDate` or row `tradeDate`, and (for today)
    statements generated before `ib_after_market` ET.
    """
    if _is_fail_envelope(raw):
        raise IngestFailed(f"Flex Web Service returned a Fail envelope for {day}")

    try:
        file_type, headers = flex_import.validate_trade_xml(raw)
    except ValueError as exc:
        raise IngestFailed(f"invalid Flex XML for {day}: {exc}") from exc

    day_str = f"{day:%Y%m%d}"
    for st in headers:
        to_date = (st.get("toDate") or "").strip().replace("-", "")
        if to_date and to_date != day_str:
            raise IngestFailed(
                f"statement toDate {to_date!r} does not match requested day {day_str}"
            )
        if now_et is not None and day == now_et.date():
            wg = _parse_when_generated_et(st.get("whenGenerated"))
            if wg is not None and wg < datetime.combine(
                day, get_settings().ib_after_market, tzinfo=_MARKET_TZ
            ):
                raise MarketStillOpen(
                    f"statement for {day} was generated before market close ({wg.isoformat()})"
                )

    orders, trades, summaries, _counts, *_ = flex_import.parse(BytesIO(raw), file_type)

    # Not paranoia: the saved query's own period ("Today") can override the
    # fd/td URL params download_day relies on to scope the request --
    # LiveFetcher.fetch already re-filters on tradeDate for exactly this
    # reason (evidence it has happened). Storing the raw response bypasses
    # that defence, so a wrong-range statement would be filed under today's
    # name unless verified here, before writing anything.
    for row in (*orders, *trades, *summaries):
        trade_date = row.get("tradeDate")
        if trade_date is not None and str(trade_date).replace("-", "") != day_str:
            raise IngestFailed(
                f"row tradeDate {trade_date!r} does not match requested day {day_str}"
            )

    return file_type, orders, trades, summaries


def fetch_and_archive_day(
    day: date,
    *,
    now: datetime | None = None,
    query_id_override: str | None = None,
    overwrite_only_if_changed: bool = False,
) -> bool:
    """Download, validate, and archive one day's trade Flex XML without DB writes.

    Returns True when the archive file is written/updated, or False when
    `overwrite_only_if_changed=True` and the existing archive has identical bytes.
    """
    now_et = (now or datetime.now(_MARKET_TZ)).astimezone(_MARKET_TZ)
    if trade_session_not_closed(day, now_et):
        if day > now_et.date():
            raise MarketStillOpen(f"{day} is in the future — refusing to ingest")
        raise MarketStillOpen(
            f"{day} session has not closed yet — refusing to ingest before market close"
        )

    raw = download_day(day, query_id_override=query_id_override).data  # type: ignore[attr-defined]
    validate_trade_payload(day, raw, now_et=now_et)

    key = f"trade-confirm/{day:%Y-%m}/ib_trades_{day:%Y%m%d}.xml"
    storage = get_storage(Bucket.IB_FLEX)
    if overwrite_only_if_changed:
        try:
            with storage.open(key) as existing_handle:
                existing = existing_handle.read()
        except FileNotFoundError:
            existing = None
        if existing is not None and (
            hashlib.sha256(existing).hexdigest() == hashlib.sha256(raw).hexdigest()
        ):
            return False

    storage.save_at(BytesIO(raw), key)
    return True


def ingest_day(day: date, *, now: datetime | None = None) -> tuple[int, int, int, int, int, int]:
    """Ingest one day's IB Flex statement. Returns flex_import.replace_day's 6-tuple
    (orders_inserted, orders_skipped, trades_inserted, trades_skipped,
    summaries_inserted, summaries_skipped).

    Idempotent: replaces all rows for `day` in one transaction while
    preserving other days and skipping cross-day multi-day GTC duplicates.
    """
    now_et = (now or datetime.now(_MARKET_TZ)).astimezone(_MARKET_TZ)
    # A past day is fetchable at any hour, so backfill and the caller's
    # multi-day catch-up window work; today is refused until ib_after_market ET
    # so no pre-close or partial session is ever archived.
    #
    # A FUTURE day is refused outright, at any hour. It is not merely
    # pointless: storage keys are named after the requested day, and
    # reconciliation's build_view resolves an omitted `day` to the LATEST day
    # across sources -- so one future-dated file would hijack the default
    # reconciliation view until someone deleted it by hand.
    if trade_session_not_closed(day, now_et):
        if day > now_et.date():
            raise MarketStillOpen(f"{day} is in the future — refusing to ingest")
        raise MarketStillOpen(
            f"{day} session has not closed yet — refusing to ingest before market close"
        )

    raw = download_day(day).data  # type: ignore[attr-defined]
    _file_type, orders, trades, summaries = validate_trade_payload(day, raw, now_et=now_et)

    counts = flex_import.replace_day(day, orders, trades, summaries)

    # Store last, so a parse/load failure never publishes a bad file. The
    # reverse window -- rows loaded but save_at then fails -- self-heals: the
    # caller's multi-day re-ingest re-downloads and writes the file again.
    storage = get_storage(Bucket.IB_FLEX)
    storage.save_at(BytesIO(raw), f"trade-confirm/{day:%Y-%m}/ib_trades_{day:%Y%m%d}.xml")

    orders_ins, orders_skip, trades_ins, trades_skip, summaries_ins, summaries_skip = counts
    logger.info(
        "ib_ingest day=%s orders=%d/%d trades=%d/%d summaries=%d/%d",
        day, orders_ins, orders_skip, trades_ins, trades_skip, summaries_ins, summaries_skip,
    )
    # Keyed on what IB SENT, never on what was inserted: the caller re-ingests
    # a multi-day window, so a day fetched yesterday legitimately inserts 0
    # today (every row dedup-skipped) and an inserted-count test would warn
    # every weekday. A real no-trade weekday statement is small (~813 bytes,
    # an empty <TradeConfirms/>) but valid, and is still stored above so
    # `StoredFetcher.days()` lists the day. WARNING is what makes a dead
    # token distinguishable from a genuinely quiet market.
    if not orders and not trades and not summaries and day.weekday() < 5:
        logger.warning(
            "ib_ingest: %s is a weekday but the statement was empty — "
            "verify the token/query id are still valid", day
        )

    return counts
