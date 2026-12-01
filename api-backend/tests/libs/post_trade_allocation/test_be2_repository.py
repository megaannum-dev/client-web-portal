"""PostTradeAllocationRepository: pure DB access for the daily contract documents.

Flush only, never commit -- the service owns the transaction boundary.

Run: .venv/Scripts/python.exe -m pytest -q tests/libs/post_trade_allocation/test_be2_repository.py
"""

from __future__ import annotations

import json
from datetime import date
from unittest.mock import MagicMock

import pytest

from app.libs.post_trade_allocation.repository import PostTradeAllocationRepository
from app.models.post_trade_allocation import CrmPostTradeAllocation, CrmPostTradeAllocationCheck


@pytest.fixture
def repo(session):
    return PostTradeAllocationRepository(session)


def test_earliest_document_date_is_none_when_empty(repo):
    assert repo.earliest_document_date() is None


def test_earliest_document_date_is_the_minimum(repo):
    repo.insert_document(date(2026, 6, 4), 1, "{}")
    repo.insert_document(date(2026, 6, 3), 1, "{}")

    assert repo.earliest_document_date() == date(2026, 6, 3)


def test_document_dates_returns_dates_in_range_once_each(repo):
    repo.insert_document(date(2026, 6, 2), 1, "{}")
    repo.insert_document(date(2026, 6, 3), 1, "{}")
    repo.insert_document(date(2026, 6, 3), 2, "{}")
    repo.insert_document(date(2026, 6, 5), 1, "{}")

    assert repo.document_dates(date(2026, 6, 3), date(2026, 6, 4)) == {date(2026, 6, 3)}
    assert repo.document_dates(date(2026, 6, 1), date(2026, 6, 30)) == {
        date(2026, 6, 2),
        date(2026, 6, 3),
        date(2026, 6, 5),
    }


def test_latest_document_picks_the_highest_version(repo):
    repo.insert_document(date(2026, 6, 3), 1, '{"v": 1}')
    repo.insert_document(date(2026, 6, 3), 3, '{"v": 3}')
    repo.insert_document(date(2026, 6, 3), 2, '{"v": 2}')
    repo.insert_document(date(2026, 6, 4), 9, '{"v": 9}')

    latest = repo.latest_document(date(2026, 6, 3))

    assert latest.version == 3
    assert json.loads(latest.document) == {"v": 3}


def test_latest_document_none_when_the_day_has_none(repo):
    assert repo.latest_document(date(2026, 6, 3)) is None


def test_newest_document_date_is_none_when_empty(repo):
    assert repo.newest_document_date() is None


def test_newest_document_date_is_the_maximum(repo):
    repo.insert_document(date(2026, 6, 4), 1, "{}")
    repo.insert_document(date(2026, 6, 3), 1, "{}")

    assert repo.newest_document_date() == date(2026, 6, 4)


def test_latest_documents_keeps_only_highest_version_per_date_in_range_ascending(repo):
    repo.insert_document(date(2026, 6, 5), 1, '{"v": 1}')
    repo.insert_document(date(2026, 6, 3), 1, '{"v": 1}')
    repo.insert_document(date(2026, 6, 3), 2, '{"v": 2}')
    repo.insert_document(date(2026, 6, 4), 3, '{"v": 3}')
    repo.insert_document(date(2026, 6, 4), 1, '{"v": 1}')
    repo.insert_document(date(2026, 6, 1), 1, '{"v": 1}')

    rows = repo.latest_documents(date(2026, 6, 3), date(2026, 6, 5))

    assert [(r.trade_date, r.version) for r in rows] == [
        (date(2026, 6, 3), 2),
        (date(2026, 6, 4), 3),
        (date(2026, 6, 5), 1),
    ]


def test_latest_documents_leaves_older_versions_readable(session, repo):
    repo.insert_document(date(2026, 6, 3), 1, '{"v": 1}')
    repo.insert_document(date(2026, 6, 3), 2, '{"v": 2}')

    repo.latest_documents(date(2026, 6, 3), date(2026, 6, 3))

    versions = session.query(CrmPostTradeAllocation.version).order_by(CrmPostTradeAllocation.version).all()
    assert [v[0] for v in versions] == [1, 2]


def test_insert_document_stores_the_given_version_matching_the_document(repo):
    doc = {"version": 4}

    row = repo.insert_document(date(2026, 6, 3), doc["version"], json.dumps(doc))

    assert row.version == json.loads(row.document)["version"] == 4


def test_insert_document_returns_a_row_with_an_id(repo):
    row = repo.insert_document(date(2026, 6, 3), 1, "{}")

    assert row.id is not None
    assert (row.trade_date, row.version, row.document) == (date(2026, 6, 3), 1, "{}")


def test_insert_check_stores_status_and_json_lists(session, repo):
    row = repo.insert_document(date(2026, 6, 3), 1, "{}")

    repo.insert_check(row.id, "rejected", [{"code": "E1"}], [])

    check = session.get(CrmPostTradeAllocationCheck, row.id)
    assert check.status == "rejected"
    assert json.loads(check.errors) == [{"code": "E1"}]
    assert json.loads(check.warnings) == []
    assert check.checked_at is not None


def test_repository_never_commits(session, repo):
    session.commit = MagicMock(side_effect=AssertionError("repository must not commit"))

    row = repo.insert_document(date(2026, 6, 3), 1, "{}")
    repo.insert_check(row.id, "accepted", [], [])
