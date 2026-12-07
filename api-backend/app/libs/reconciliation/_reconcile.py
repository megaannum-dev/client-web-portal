"""Cross-system break detection over the assembled trade tree.

Pure and DB-free: takes the trades ``build_view`` folded plus the set of sources
that actually loaded, annotates the nodes in place, and returns the roll-up.
Lives beside ``unified.py`` rather than under ``sources/`` because it consumes
the wire contract, not source tables.

Rule: fills pair by id; orders and trades roll up.

Real reconciliation happens ONLY at fill level. Each fill carries a ``fill_key``
(``account|IB tradeID``): IB and CRM take it from the Flex ``tradeID``, PC from its
``pc_ib_links`` row. One key is one fill seen by up to three systems. Orders and
trades are grouping for display -- an order's or trade's breaks are the union of
the fills beneath it, and a fill break always marks both. An order with no fills
(a PC cancel, or nothing anywhere) is never a break.

``pair_fills`` runs BEFORE the tree is built: it anchors a CRM/PC fill to its IB
counterpart's trade so a disagreement on symbol/date/side shows up as a field
break on the linked fills rather than as "missing on both sides".
"""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from typing import TYPE_CHECKING

from app.libs.reconciliation.differences import COMMISSION_TOL, PRICE_TOL
from app.schemas.unified_execution import ExecutionNode, OrderNode, ReconSummary

if TYPE_CHECKING:
    from app.schemas.unified_execution import TradeNode, UnifiedExecutionRow, _Node

# Plain equality, compared across the members of one fill group. qty/price/fee have
# their own rules below. `exchange` is CRM<->IB only: PC has no venue column.
_COMPARED = (
    "account",
    "symbol",
    "trade_date",
    "direction",
    "currency",
    "asset_cat",
    "sub_cat",
    "exchange",
)


def _zero_fill_cancel(row: _Node) -> bool:
    """A PC row cancelled before any fill -- it never reached the broker.

    Gates on QUANTITY, never on the status string: order 22|8 is Canceled with
    qty_abs=1 and a real fee, and DOES have an IB counterpart.
    """
    return row.status == "Canceled" and not row.qty


def pair_fills(rows: list[UnifiedExecutionRow]) -> None:
    """Anchor each CRM/PC fill to its IB counterpart's trade key, in place.

    The broker is the reference. Run on the flat rows before ``build_trades``.
    """
    groups: dict[str, list[UnifiedExecutionRow]] = defaultdict(list)
    for r in rows:
        if r.txn_type == "execution" and r.fill_key:
            groups[r.fill_key].append(r)
    for members in groups.values():
        ib = next((r for r in members if r.system == "IB"), None)
        if ib is None:
            continue
        key = (ib.account, ib.symbol, ib.trade_date, ib.direction)
        for r in members:
            if r is not ib:
                r.anchor = key


def _spread(values: list[Decimal], tol: Decimal) -> bool:
    return len(values) > 1 and max(values) - min(values) > tol


def _compare_group(members: list[ExecutionNode]) -> list[str]:
    """Field names on which the members of one fill group disagree."""
    found: list[str] = []
    qtys = {e.qty for e in members if e.qty is not None}
    if len(qtys) > 1:
        found.append("qty")
    if _spread([e.price for e in members if e.price is not None], PRICE_TOL):
        found.append("price")
    for field in _COMPARED:
        values = {
            v
            for e in members
            if not (field == "exchange" and e.system == "PC") and (v := getattr(e, field)) is not None
        }
        if len(values) > 1:
            found.append(field)
    # Commission only between like currencies: this also skips PC (always USD) vs an
    # IB commission booked in another currency, as the difference report does.
    by_currency: dict[str, list[Decimal]] = defaultdict(list)
    for e in members:
        if e.fee is not None and e.fee_currency:
            by_currency[e.fee_currency].append(e.fee)
    if any(_spread(fees, COMMISSION_TOL) for fees in by_currency.values()):
        found.append("fee")
    return found


def _placeholder(
    trade: TradeNode, system: str, grain: str, ref: str, present: list[str]
) -> OrderNode | ExecutionNode:
    """An empty stand-in for a record `system` does not have.

    Every economic field is None -- the point is to make the gap renderable in
    place and referenceable from the summary, not to invent a value for it.
    """
    cls = OrderNode if grain == "order" else ExecutionNode
    return cls(
        system=system,  # type: ignore[arg-type]
        account=trade.account,
        txn_type=grain,  # type: ignore[arg-type]
        symbol=trade.symbol,
        descrpt=trade.descrpt,
        exchange=None,
        currency=None,
        asset_cat=trade.asset_cat,
        sub_cat=trade.sub_cat,
        trade_date=trade.trade_date,
        direction=trade.direction,
        price=None,
        qty=None,
        trade_amt=None,
        fee=None,
        settlement_amt=None,
        status=None,
        txn_time_utc=None,
        group_ref="",
        ref=ref,
        trade_ref=trade.ref,
        missing=True,
        missing_from=present,
    )


def reconcile(trades: list[TradeNode], live: set[str]) -> ReconSummary:
    """Annotate `trades` in place with breaks and missing placeholders; return the roll-up."""
    summary = ReconSummary(broken_rows=[], missing_rows=[], by_field={}, missing_by_system={})
    if len(live) < 2:
        # Nothing to reconcile against. Reporting "missing on IB" when IB simply
        # failed to load would be a lie -- `warnings` already covers that case.
        return summary

    by_field: defaultdict[str, int] = defaultdict(int)
    missing_by_system = {s: 0 for s in sorted(live)}

    # One unit = one fill group (shared fill_key); a keyless fill is a unit of its own.
    units: dict[object, list[tuple[TradeNode, ExecutionNode]]] = {}
    for t in trades:
        for o in t.orders:
            for e in o.executions:
                if not e.missing:
                    units.setdefault(e.fill_key or ("_", len(units)), []).append((t, e))

    stand_in_orders: dict[tuple[str, str], OrderNode] = {}
    counter: defaultdict[str, int] = defaultdict(int)

    def host(trade: TradeNode, system: str) -> OrderNode:
        # The system's own order in this trade; a stand-in order when it has none.
        # A zero-fill cancel is not a host: it would turn a never-broken order broken.
        for o in trade.orders:
            if o.system == system and not o.missing and not _zero_fill_cancel(o):
                return o
        if (trade.ref, system) not in stand_in_orders:
            counter[trade.ref] += 1
            stand_in = _placeholder(
                trade, system, "order", f"O|{system}|missing|{trade.ref}|{counter[trade.ref]}", []
            )
            trade.orders.append(stand_in)  # type: ignore[arg-type]
            stand_in_orders[(trade.ref, system)] = stand_in  # type: ignore[assignment]
        return stand_in_orders[(trade.ref, system)]

    for unit in units.values():
        members = [e for _, e in unit]
        present = sorted({e.system for e in members})
        absent = sorted(s for s in live if s not in present)

        for field in _compare_group(members):
            for e in members:
                e.breaks.append(field)
            by_field[field] += 1
        for e in members:
            e.missing_from = absent
            if e.system == "PC" and e.link != "pc":
                e.breaks.append("link")
                by_field["link"] += 1
                summary.unlinked_pc_rows.append(e.ref)

        trade = unit[0][0]
        for s in absent:
            parent = host(trade, s)
            counter[trade.ref] += 1
            parent.executions.append(
                _placeholder(  # type: ignore[arg-type]
                    trade, s, "execution", f"E|{s}|missing|{trade.ref}|{counter[trade.ref]}", present
                )
            )
            if parent.missing:
                parent.missing_from = sorted(set(parent.missing_from) | set(present))
            missing_by_system[s] += 1

    # Roll-up: an order's breaks are its fills' breaks (plus "missing"), a trade's are
    # its orders'. Orders without fills stay clean.
    for t in trades:
        t_breaks: set[str] = set()
        t_missing: set[str] = set()
        for o in t.orders:
            if o.missing:
                continue
            o_breaks: set[str] = set()
            o_missing: set[str] = set()
            for e in o.executions:
                if e.missing:
                    o_breaks.add("missing")
                    continue
                o_breaks.update(e.breaks)
                o_missing.update(e.missing_from)
                if e.missing_from:
                    o_breaks.add("missing")
            o.breaks = sorted(o_breaks)
            o.missing_from = sorted(o_missing)
            t_breaks |= o_breaks
            t_missing |= o_missing
        t.breaks = sorted(t_breaks)
        t.missing_from = sorted(t_missing)

    for t in trades:
        for o in t.orders:
            for node in (o, *o.executions):
                if node.missing:
                    summary.missing_rows.append(node.ref)
                elif node.breaks:
                    summary.broken_rows.append(node.ref)

    summary.by_field = dict(by_field)
    summary.missing_by_system = missing_by_system
    return summary
