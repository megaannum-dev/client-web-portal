"""Generate the CRM's daily ib_difference rows (contract v1.2) into crm_ib_differences.

For each trade date whose latest post-trade booking (crm_post_trade_allocations) has not been checked yet, compare it
with PC's fills and splits, sign the result, check it against the contract and insert one row. A row is written even
when nothing differs ("checked, nothing new"), once per booking version, so PC can tell missing from nothing-to-report.
Never inserts an unsigned row: without a signing key nothing is written and the next run retries.
"""
from __future__ import annotations

import json
import logging
import os
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.crm_contract import US_HOLIDAYS, Context, check_issues, status_of
from app.core.signing import SigningUnavailable, sign, signing_available
from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository
from app.libs.reconciliation import contract  # noqa: F401  registers ("ib_difference", "1.0")
from app.libs.reconciliation import ib_difference
from app.libs.reconciliation.differences import diff
from app.libs.reconciliation.pc_records import alloc_fills, order_splits, pc_fills
from app.models.crm_records import CrmIbDifference

logger = logging.getLogger(__name__)

_NY = ZoneInfo("America/New_York")
# ponytail: only bookings from the last N days are re-checked; widen if a booking can be revised later than that.
LOOKBACK_DAYS = int(os.getenv("IB_DIFFERENCE_LOOKBACK_DAYS", "30"))


def _rows_for_date(db: Session, day: date) -> list[dict]:
    rows = db.query(CrmIbDifference).filter(CrmIbDifference.trade_date == day).order_by(CrmIbDifference.id).all()
    return [json.loads(r.document) for r in rows]


def generate_differences(db: Session) -> list[tuple[date, int]]:
    """Check every unchecked booking version in the lookback window. Returns [(trade_date, row id)] written."""
    settings = get_settings()
    if len(settings.ib_accounts) != 1:
        raise RuntimeError(f"ib_difference needs exactly one FA master in settings.ib_accounts, "
                           f"got {sorted(settings.ib_accounts)}")
    fa_master, sub_accounts = next(iter(settings.ib_accounts.items()))
    accounts = set(sub_accounts)
    if not signing_available():
        logger.warning("ib_difference: no signing key; nothing written, will retry next run")
        return []

    today = datetime.now(_NY).date()
    out: list[tuple[date, int]] = []
    for booking in PostTradeAllocationRepository(db).latest_documents(today - timedelta(days=LOOKBACK_DAYS), today):
        day = booking.trade_date
        earlier = _rows_for_date(db, day)
        if max((d["post_trade_version"] or 0 for d in earlier), default=0) >= booking.version:
            continue                                    # this booking version is already checked
        try:
            with db.begin_nested():
                row_id = _check_one(db, day, json.loads(booking.document), earlier, fa_master, accounts, today)
            db.commit()
        except SigningUnavailable:
            db.rollback()
            logger.warning("ib_difference: signing key went away; stopping, will retry next run")
            break
        except Exception:
            db.rollback()
            logger.exception("ib_difference: check failed for %s", day)
            continue
        if row_id is not None:
            out.append((day, row_id))
    return out


def _check_one(db: Session, day: date, pta_doc: dict, earlier: list[dict], fa_master: str, accounts: set[str],
               today: date) -> int | None:
    found = diff(pta_doc, pc_fills(db, day, accounts), order_splits(db, day), alloc_fills(db, day))
    sends = ib_difference.assign_ids(found, earlier)
    doc = sign(ib_difference.build(sends, pta_doc=pta_doc, fa_master=fa_master))
    ctx = Context(fa_master, accounts, US_HOLIDAYS, today=today,
                  known_differences=ib_difference.known_differences(earlier))
    errors, warnings = check_issues(doc, ctx, signed=True)
    status = status_of(errors, warnings)
    if errors:     # our own bug: PC would refuse it, so don't write it
        logger.error("ib_difference %s not written: check=%s errors=%s", day, status, [e.as_dict() for e in errors])
        return None
    row = CrmIbDifference(trade_date=day, document=json.dumps(doc, ensure_ascii=False))
    db.add(row)
    db.flush()
    logger.info("ib_difference %s row=%s booking=v%s differences=%s check=%s warnings=%s",
                day, row.id, pta_doc["version"], len(sends), status, [w.code for w in warnings])
    return row.id
