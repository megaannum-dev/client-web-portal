"""Daily IB Activity Flex ("AF") statement: download, validate, archive raw XML.

Sibling of app.core.ib_ingest (same ordering rule: validate in memory, write
the storage key LAST, so a failed day leaves no file and the scheduler's gap
fill retries it). No DB writes: the archive is the only store, and `parse`
reads back just the few facts the allocation report needs -- never names,
addresses, emails or dates of birth.
"""

from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from io import BytesIO

from app.core.config import get_settings
from app.core.flex_query import FlexUnavailable, download_day
from app.core.ib_ingest import (
    _MARKET_TZ,
    IngestFailed,
    MarketStillOpen,
    _is_fail_envelope,
)
from app.core.storage import Bucket, get_storage

logger = logging.getLogger(__name__)

_CLIENT_RE = re.compile(r"^(U|DU)[0-9]{5,9}$")
_MASTER_RE = re.compile(r"^F[0-9]{5,9}$")
_DATE_RE = re.compile(r"(\d{4})(\d{2})(\d{2})")


class ActivityParseError(ValueError):
    """The statement is not a well-formed Activity Flex file. Messages name
    the field, never its value."""


@dataclass(frozen=True)
class ActivityAccount:
    ib_account: str
    date_opened: date
    ending_value: Decimal


@dataclass(frozen=True)
class ActivityFacts:
    fa_master: str
    statement_date: date
    accounts: tuple[ActivityAccount, ...]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _date(text: str | None, where: str) -> date:
    match = _DATE_RE.fullmatch((text or "").strip())
    if not match:
        raise ActivityParseError(f"{where}: not YYYYMMDD")
    try:
        return date(int(match[1]), int(match[2]), int(match[3]))
    except ValueError:
        raise ActivityParseError(f"{where}: not a date") from None


def _decimal(text: str | None, where: str) -> Decimal:
    try:
        number = Decimal((text or "").strip())
    except InvalidOperation:
        raise ActivityParseError(f"{where}: not a number") from None
    if not number.is_finite():
        raise ActivityParseError(f"{where}: not a finite number")
    return number


def _one_child(statement: ET.Element, name: str, account: str) -> ET.Element:
    found = [el for el in statement if _local(el.tag) == name]
    if len(found) != 1:
        raise ActivityParseError(f"{account}: expected one {name}, found {len(found)}")
    return found[0]


def parse(source: bytes | object) -> ActivityFacts:
    """`source` is the raw bytes or a binary file handle."""
    try:
        root = ET.parse(BytesIO(source) if isinstance(source, bytes) else source).getroot()
    except ET.ParseError:
        raise ActivityParseError("not well-formed XML") from None
    if _local(root.tag) != "FlexQueryResponse":
        raise ActivityParseError("root is not FlexQueryResponse")
    statements = [el for el in root.iter() if _local(el.tag) == "FlexStatement"]
    if not statements:
        raise ActivityParseError("no FlexStatement")

    masters: list[str] = []
    clients: list[ET.Element] = []
    for st in statements:
        account = st.attrib.get("accountId", "").strip()
        if _MASTER_RE.fullmatch(account):
            masters.append(account)
        elif _CLIENT_RE.fullmatch(account):
            clients.append(st)
        else:
            raise ActivityParseError("accountId is neither a master (F) nor a client (U or DU)")
    if len(masters) != 1:
        raise ActivityParseError(f"expected one master account, found {len(masters)}")

    to_dates = {st.attrib.get("toDate", "") for st in statements}
    if len(to_dates) != 1 or "" in to_dates:
        raise ActivityParseError("statements do not share one toDate")

    accounts: list[ActivityAccount] = []
    seen: set[str] = set()
    for st in clients:
        account = st.attrib["accountId"].strip()
        if account in seen:
            raise ActivityParseError("duplicate client account")
        seen.add(account)
        info = _one_child(st, "AccountInformation", account)
        nav = _one_child(st, "ChangeInNAV", account)
        accounts.append(
            ActivityAccount(
                ib_account=account,
                date_opened=_date(info.attrib.get("dateOpened"), f"{account}.dateOpened"),
                ending_value=_decimal(nav.attrib.get("endingValue"), f"{account}.endingValue"),
            )
        )
    return ActivityFacts(masters[0], _date(next(iter(to_dates)), "toDate"), tuple(accounts))


def _key(day: date) -> str:
    return f"activity/{day:%Y-%m}/ib_activity_{day:%Y%m%d}.xml"


def download_activity_day(day: date) -> bytes:
    return download_day(day, "ib_flex_activity_query_id").data  # type: ignore[attr-defined]


def ingest_activity_day(day: date, *, now: datetime | None = None) -> None:
    """Archive one day's Activity Flex statement. Same future/market-open
    guards as ib_ingest.ingest_day; archives last."""
    now = now or datetime.now(_MARKET_TZ)
    if day > now.date():
        raise MarketStillOpen(f"{day} is in the future — refusing to ingest")
    if day == now.date() and now.time() < get_settings().ib_after_market:
        raise MarketStillOpen(f"{day} is still in progress — refusing to ingest before market close")

    raw = download_activity_day(day)
    if _is_fail_envelope(raw):
        raise IngestFailed(f"Flex Web Service returned a Fail envelope for {day}")
    facts = parse(raw)
    # The saved query's own period can override the fd/td params (see
    # ib_ingest); a wrong-range statement must not be filed under this day.
    if facts.statement_date != day:
        raise IngestFailed(f"statement toDate does not match requested day {day}")

    get_storage(Bucket.IB_FLEX).save_at(BytesIO(raw), _key(day))
    logger.info("flex_activity day=%s accounts=%d", day, len(facts.accounts))


def archived_activity_days() -> list[date]:
    """Days with an archived activity FILE (filename parse only)."""
    found: list[date] = []
    for stored in get_storage(Bucket.IB_FLEX).list("activity"):
        digits = stored.filename.rsplit(".", 1)[0][-8:]  # "ib_activity_YYYYMMDD"
        if digits.isdigit() and len(digits) == 8:
            found.append(date(int(digits[:4]), int(digits[4:6]), int(digits[6:8])))
    return found


def load_activity(day: date) -> ActivityFacts:
    try:
        handle = get_storage(Bucket.IB_FLEX).open(_key(day))
    except FileNotFoundError as exc:
        raise FlexUnavailable(f"no stored IB activity statement for {day:%Y-%m-%d}") from exc
    with handle:
        return parse(handle)
