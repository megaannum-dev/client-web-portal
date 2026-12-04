"""PC-side records for the ib_difference report: trade fills and order splits."""

from __future__ import annotations

import ast
from datetime import date
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.libs.reconciliation.differences import _shares, _split_diffs
from app.models.crm_records import PcOrderSplit
from app.models.pc_data import PcIbLink, PcTrade
from app.models.pm import ClientIbAccount, Model
from app.models.reconciliation import Trade
from app.models.users import ClientProfile

# security_type -> (asset_category, uses underlying_symbol, carries expiry/strike/right)
_SECURITY = {
    "equity": ("STK", False, False),
    "stock": ("STK", False, False),
    "equity_option": ("OPT", True, True),
    # ponytail: PC's futures security_type strings are unknown; such rows get no instrument (kind `other`) until known.
}


def parse_tag(raw: str | None) -> dict:
    try:
        tag = ast.literal_eval(raw)
    except Exception:
        return {}
    return tag if isinstance(tag, dict) else {}


def _id(value) -> str | None:
    text = str(value).strip() if value is not None else ""
    return text or None


def _num(value):
    if value is None:
        return None
    d = Decimal(str(value))
    return int(d) if d == d.to_integral_value() else float(d)


def _instrument(row: PcTrade, tag: dict) -> dict | None:
    conid = tag.get("IBConid")
    if isinstance(conid, bool):
        return None
    if isinstance(conid, str) and conid.strip().isdigit():
        conid = int(conid.strip())
    if not isinstance(conid, int) or conid < 1:
        return None
    spec = _SECURITY.get(row.security_type)
    if spec is None:
        return None
    category, use_underlying, derivative = spec
    inst = {
        "ib_conid": conid,
        "asset_category": category,
        "symbol": (row.underlying_symbol if use_underlying else None) or row.symbol,
        "currency": row.quote_currency,
        "multiplier": _num(row.contract_multiplier),
    }
    if derivative:
        inst["expiry"] = row.option_expiry.isoformat() if row.option_expiry else None
        inst["strike"] = _num(row.strike_price)
        inst["right"] = row.option_right
    return {k: v for k, v in inst.items() if v is not None}


def _fill(row: PcTrade, link: PcIbLink | None) -> dict:
    # IB ids come only from pc_ib_links; strategy_tag is read for instrument fields only.
    tag = parse_tag(row.strategy_tag)
    order_id = (link.ib_order_id if link else None) or ""
    order_id = order_id.strip()
    return {
        "source_event_id": row.source_event_id,
        "ib_account": row.account_id,
        "side": (row.side or "").upper(),
        "quantity": abs(Decimal(str(row.fill_quantity_abs))) if row.fill_quantity_abs is not None else Decimal(0),
        "price": None if row.fill_price is None else Decimal(str(row.fill_price)),
        "fee_usd": None if row.fee_usd is None else Decimal(str(row.fee_usd)),
        "link_class": (link.link_class or None) if link else None,
        "ib_exec_id": _id(link.ib_exec_id) if link else None,
        "ib_trade_id": _id(link.ib_trade_id) if link else None,
        "ib_order_id": int(order_id) if order_id.isascii() and order_id.isdigit() else None,
        "instrument": _instrument(row, tag),
    }


def pc_fills(db: Session, day: date, accounts: set[str]) -> list[dict]:
    if not accounts:
        return []
    rows = db.execute(
        select(PcTrade, PcIbLink)
        .outerjoin(PcIbLink, PcIbLink.source_event_id == PcTrade.source_event_id)
        .where(PcTrade.trade_date_et == day, PcTrade.account_id.in_(accounts))
        .order_by(PcTrade.source_event_id)
    )
    return [_fill(t, link) for t, link in rows]


def order_splits(db: Session, day: date) -> list[dict]:
    rows = db.scalars(
        select(PcOrderSplit)
        .where(PcOrderSplit.trade_date == day)
        .order_by(PcOrderSplit.order_ref, PcOrderSplit.ib_account)
    )
    return [{"order_ref": r.order_ref, "ib_account": r.ib_account, "quantity": int(r.quantity)} for r in rows]


def alloc_fills(db: Session, day: date) -> list[dict]:
    """Execution-grain ALLOC trades for the day. Quantity stays signed; the diff floors abs(quantity)."""
    token = day.strftime("%Y%m%d")
    rows = db.scalars(
        select(Trade)
        .where(
            Trade.tradeDate == token,
            Trade.buySell == "ALLOC",
            Trade.orderReference.is_not(None),
            Trade.orderReference != "",
        )
        .order_by(Trade.orderReference, Trade.accountId, Trade.tradeID)
    )
    return [
        {"order_ref": row.orderReference, "ib_account": row.accountId, "quantity": row.quantity}
        for row in rows
        if row.orderReference and row.accountId and row.quantity is not None
    ]


def _account_labels(db: Session, accounts: set[str]) -> dict[str, tuple[str | None, str | None]]:
    if not accounts:
        return {}
    rows = db.execute(
        select(ClientIbAccount.ib_account, ClientProfile.client_ref, Model.code)
        .join(ClientProfile, ClientProfile.user_id == ClientIbAccount.user_id)
        .join(Model, Model.id == ClientIbAccount.model_id)
        .where(ClientIbAccount.ib_account.in_(accounts))
    ).all()
    return {account: (client_ref, code) for account, client_ref, code in rows if account}


def allocation_board(db: Session, day: date) -> dict:
    """One PC/IB pair per (order_ref, ib_account).

    IB quantity is the floored absolute ALLOC execution size. A pair is broken
    when a side is missing or `_split_diffs` reports split_differs.
    """
    token = day.strftime("%Y%m%d")
    trades = db.scalars(
        select(Trade).where(
            Trade.tradeDate == token,
            Trade.buySell == "ALLOC",
            Trade.orderReference.is_not(None),
            Trade.orderReference != "",
        )
    ).all()
    splits = db.scalars(select(PcOrderSplit).where(PcOrderSplit.trade_date == day)).all()

    ib: dict[tuple[str, str], dict] = {}
    for trade in trades:
        ref, account = trade.orderReference, trade.accountId
        if not ref or not account or trade.quantity is None:
            continue
        slot = ib.get((ref, account))
        if slot is None:
            slot = {
                "shares": Decimal(0),
                "notional": Decimal(0),
                "commission": Decimal(0),
                "priced": False,
                "charged": False,
            }
            ib[(ref, account)] = slot
        shares = _shares(trade.quantity)
        slot["shares"] += shares
        if trade.price is not None and shares:
            slot["notional"] += shares * Decimal(str(trade.price))
            slot["priced"] = True
        if trade.commission is not None:
            slot["commission"] += abs(Decimal(str(trade.commission)))
            slot["charged"] = True

    pc = {
        (split.order_ref, split.ib_account): {
            "quantity": int(split.quantity),
            "strategy_code": split.strategy_code,
        }
        for split in splits
    }
    broken = {
        (row["order_ref"], row["ib_account"])
        for row in _split_diffs(
            day.isoformat(),
            [
                {"order_ref": ref, "ib_account": account, "quantity": slot["shares"]}
                for (ref, account), slot in ib.items()
            ],
            [
                {"order_ref": ref, "ib_account": account, "quantity": row["quantity"]}
                for (ref, account), row in pc.items()
            ],
        )
    }
    labels = _account_labels(db, {account for _, account in set(ib) | set(pc)})

    pairs = []
    for ref, account in sorted(set(ib) | set(pc)):
        ib_slot = ib.get((ref, account))
        pc_slot = pc.get((ref, account))
        shares = ib_slot["shares"] if ib_slot else Decimal(0)
        client_ref, model_code = labels.get(account, (None, None))
        pairs.append({
            "order_ref": ref,
            "ib_account": account,
            "quantity": int(shares) if ib_slot else None,
            "avg_price": float(ib_slot["notional"] / shares) if ib_slot and ib_slot["priced"] and shares else None,
            "commission_usd": float(ib_slot["commission"]) if ib_slot and ib_slot["charged"] else None,
            "client_ref": client_ref,
            "model_code": model_code or (pc_slot or {}).get("strategy_code"),
            "broken": (ref, account) in broken or ib_slot is None or pc_slot is None,
            "pc_quantity": pc_slot["quantity"] if pc_slot else None,
            "ib_quantity": int(shares) if ib_slot else None,
        })
    return {
        "day": day,
        "split_differs": sum(1 for pair in pairs if pair["broken"]),
        "orders": len({pair["order_ref"] for pair in pairs}),
        "quantity_filled": sum(pair["ib_quantity"] or 0 for pair in pairs),
        "client_accounts": len({pair["ib_account"] for pair in pairs}),
        "pairs": pairs,
    }
