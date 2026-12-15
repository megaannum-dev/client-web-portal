"""Allocation report wire schemas: unified SnapshotViewOut for both live drafts and stored snapshots."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, SerializerFunctionWrapHandler, model_serializer


class PcStatusOut(BaseModel):
    status: str
    errors: list[str]
    warnings: list[str]
    checkedAt: datetime


class AllocationModelOut(BaseModel):
    model_code: str
    capital_total_usd: float
    account_count: int


class AllocationAccountOut(BaseModel):
    ib_account: str
    client_ref: str
    model_code: str
    capital_usd: float
    account_value_usd: float
    status: str
    effective_from: str
    permissions: list[str]
    mandate_ok: bool
    change: str
    note: str | None = None
    cash_date: str | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        if self.note is None:
            data.pop("note", None)
        if self.cash_date is None:
            data.pop("cash_date", None)
        return data


class IntegrityOut(BaseModel):
    body_sha256: str
    key_id: str
    signature: str


class SnapshotViewOut(BaseModel):
    schema_version: str = "1.0"
    report_type: str = "allocation_report"
    report_id: str | None = None
    sequence: int
    trade_date: str
    as_of: str | None = None
    fa_master: str
    prepared_by: str = "crm"
    approved_by: str | None = None
    approved_by_name: str | None = None
    models: list[AllocationModelOut]
    accounts: list[AllocationAccountOut]
    integrity: IntegrityOut | None = None
    pc: PcStatusOut | None = None

    @model_serializer(mode="wrap")
    def _serialize(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data = handler(self)
        for key in ("report_id", "as_of", "approved_by", "approved_by_name", "integrity"):
            if getattr(self, key) is None:
                data.pop(key, None)
        if self.report_id is None:
            data.pop("pc", None)
        return data


class DraftOut(BaseModel):
    draft: SnapshotViewOut | None
    snapshots: list[SnapshotViewOut]
    activityMissing: bool
    nonTradingDay: str | None = None
    draftOpenHkt: str = "17:00"
    deadlineHkt: str
    isOpenWindow: bool = False
    snapshotTradeDates: list[str] = Field(default_factory=list)
    sourceDay: str | None = None
    activityDays: list[str]
    usHolidays: list[str]


class HistoryOut(BaseModel):
    sourceDay: str
    tradeDate: str | None
    snapshots: list[SnapshotViewOut]


class ApproveIn(BaseModel):
    draft: SnapshotViewOut


class ApproveOut(BaseModel):
    sequence: int
    reportId: str
    tradeDate: str
