"""Build an ib_difference document from the differ's output and what earlier rows for the day already said.

Pure: no DB, no signing. The table is a log (FORMAT-records §4): the latest row naming an id is that difference's
state, and leaving an id out never closes it. So a re-check only re-sends differences that are new or changed, and a
difference keeps the id it was first given. Ids are `D-<YYYYMMDD of its trade date>-<NNNN>`, never reused.
"""
from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone

PREPARED_BY = "crm.ib-difference"


def natural_key(d: dict) -> tuple:
    """What makes two rows the same difference across checks."""
    ref = d.get("ib_exec_id") or d.get("ib_trade_id") or d.get("order_ref")
    if not ref:     # ponytail: no IB id at all (a PC row without a usable tag) - its own figures are the only identity
        ref = "pc:" + json.dumps(d.get("pc_has"), sort_keys=True)
    return d["trade_date"], d["ib_account"], d["kind"], ref, (d.get("instrument") or {}).get("ib_conid")


def _payload(d: dict) -> str:
    return json.dumps({k: v for k, v in d.items() if k != "difference_id"}, sort_keys=True)


def known_differences(earlier_docs: list[dict]) -> dict:
    """difference_id -> (trade_date, ib_account, kind), for the checker's difference.id_changed rule."""
    return {d["difference_id"]: (d["trade_date"], d["ib_account"], d["kind"])
            for doc in earlier_docs for d in doc["differences"]}


def assign_ids(found: list[dict], earlier_docs: list[dict]) -> list[dict]:
    """Differences to send now (new or changed since the latest row naming them), each with its difference_id.

    `earlier_docs` are this day's earlier ib_difference documents in row order.
    """
    latest: dict[tuple, tuple[str, str]] = {}          # natural key -> (id, payload last sent)
    top: dict[str, int] = {}                           # YYYYMMDD -> highest NNNN issued
    for doc in earlier_docs:
        for d in doc["differences"]:
            latest[natural_key(d)] = (d["difference_id"], _payload(d))
            prefix, _, n = d["difference_id"].rpartition("-")
            if n.isdigit():
                top[prefix] = max(top.get(prefix, 0), int(n))
    out, seen = [], set()
    for d in found:
        key = natural_key(d)
        if key in seen:     # identical twin in one check (no ids, same figures): one row says it
            continue
        seen.add(key)
        if key in latest:
            diff_id, sent = latest[key]
            if sent == _payload(d):
                continue                                # nothing new to say
        else:
            prefix = "D-" + d["trade_date"].replace("-", "")
            top[prefix] = top.get(prefix, 0) + 1
            diff_id = f"{prefix}-{top[prefix]:04d}"
        out.append({"difference_id": diff_id, **d})
    return out


def assign_ids_and_resolutions(
    found: list[dict],
    earlier_docs: list[dict],
    *,
    resolution_code: str = "crm_corrected",
) -> list[dict]:
    """Differences to send now: new, changed, re-opened, or auto-resolved since earlier checks.

    `earlier_docs` are this day's earlier ib_difference documents in chronological row order.
    Any difference whose latest row is `"open"` and whose natural key is absent from `found`
    is emitted with `"status": "resolved"` and `"resolution": resolution_code`.
    """
    latest_by_key: dict[tuple, tuple[str, str, dict]] = {}  # natural key -> (id, payload, row)
    latest_by_id: dict[str, dict] = {}                      # difference_id -> latest row
    top: dict[str, int] = {}                                # D-YYYYMMDD -> highest NNNN issued
    for doc in earlier_docs:
        for d in doc["differences"]:
            latest_by_key[natural_key(d)] = (d["difference_id"], _payload(d), d)
            latest_by_id[d["difference_id"]] = d
            prefix, _, n = d["difference_id"].rpartition("-")
            if n.isdigit():
                top[prefix] = max(top.get(prefix, 0), int(n))

    out: list[dict] = []
    active_keys: set[tuple] = set()
    for d in found:
        key = natural_key(d)
        if key in active_keys:      # identical twin in one check (no ids, same figures): one row says it
            continue
        active_keys.add(key)
        if key in latest_by_key:
            diff_id, last_payload, last_row = latest_by_key[key]
            if last_row.get("status") == "open" and last_payload == _payload(d):
                continue                                # nothing new to say
        else:
            prefix = "D-" + d["trade_date"].replace("-", "")
            top[prefix] = top.get(prefix, 0) + 1
            diff_id = f"{prefix}-{top[prefix]:04d}"
        out.append({"difference_id": diff_id, **d})

    for diff_id, last_row in latest_by_id.items():
        if last_row.get("status") == "open" and natural_key(last_row) not in active_keys:
            closing = copy.deepcopy(last_row)
            closing["status"] = "resolved"
            closing["resolution"] = resolution_code
            out.append(closing)

    return out


def build(differences: list[dict], *, pta_doc: dict, fa_master: str, now: datetime | None = None) -> dict:
    """The unsigned document for the PTA document's trade date (the service signs it)."""
    return {
        "schema_version": "1.0",
        "report_type": "ib_difference",
        "report_id": str(uuid.uuid4()),
        "trade_date": pta_doc["trade_date"],
        "as_of": (now or datetime.now(timezone.utc)).isoformat(timespec="seconds"),
        "fa_master": fa_master,
        "prepared_by": PREPARED_BY,
        "source": dict(pta_doc["source"]),
        "post_trade_version": pta_doc["version"],
        "difference_count": len(differences),
        "differences": differences,
    }
