"""Allocation report wire schemas (camelCase envelope; `content` is the contract body in its own snake_case)."""

from __future__ import annotations

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel


class IssueOut(BaseModel):
    code: str
    path: str
    message: str


class PcStatusOut(BaseModel):
    status: str
    errors: list[str]
    warnings: list[str]
    checkedAt: datetime


class SnapshotViewOut(BaseModel):
    sequence: int
    reportId: str
    tradeDate: str
    sourceDay: str
    createdAt: datetime
    approvedBy: str
    content: dict[str, Any]
    pc: PcStatusOut | None  # None until PC has checked it


class DraftOut(BaseModel):
    tradeDate: str | None  # None when nonTradingDay is set or no statement archived
    sourceDay: str | None  # the statement day the draft is built from
    nonTradingDay: str | None = None  # set ("YYYY-MM-DD") when today in HKT is a weekend or US holiday
    activityMissing: bool  # True: no statement for sourceDay yet, retried at the next scheduled fetch
    deadlineHkt: str  # "HH:MM", Asia/Hong_Kong
    content: dict[str, Any] | None
    draftDigest: str | None
    errors: list[IssueOut]
    warnings: list[IssueOut]
    activityDays: list[str]
    usHolidays: list[str]
    latestSnapshot: SnapshotViewOut | None = None


class HistoryOut(BaseModel):
    sourceDay: str
    tradeDate: str | None
    activityDays: list[str]
    snapshot: SnapshotViewOut | None


class ApproveIn(BaseModel):
    tradeDate: date
    draftDigest: str


class ApproveOut(BaseModel):
    sequence: int
    reportId: str
    tradeDate: str
