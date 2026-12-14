"""Allocation report repository: pure DB access. No document building; the service owns the commit."""

from __future__ import annotations

import uuid
from datetime import date

from sqlalchemy.orm import Session

from app.models.allocation_report import CrmAllocationSnapshot, PcAllocationStatus
from app.models.onboarding import (
    ClientAllotmentRedemption,
    ClientOnboarding,
    DocStatus,
    OnboardingDocument,
    OnboardingStatus,
)
from app.models.pm import ClientIbAccount, ClientSubscription, Model, ModelStatus
from app.models.users import ClientProfile

ACCEPTED_PC_STATUSES = ("accepted", "accepted_with_warnings")


class AllocationReportRepository:
    def __init__(self, db: Session) -> None:
        self.db = db

    def latest_accepted_snapshot(self, on_or_before: date | None = None) -> CrmAllocationSnapshot | None:
        q = (
            self.db.query(CrmAllocationSnapshot)
            .join(PcAllocationStatus, PcAllocationStatus.snapshot_id == CrmAllocationSnapshot.id)
            .filter(PcAllocationStatus.status.in_(ACCEPTED_PC_STATUSES))
        )
        if on_or_before is not None:
            q = q.filter(CrmAllocationSnapshot.trade_date <= on_or_before)
        return q.order_by(
            CrmAllocationSnapshot.created_at.desc(),
            CrmAllocationSnapshot.id.desc(),
        ).first()

    def insert_snapshot(self, trade_date, sequence: int, report_id: str, document: str) -> CrmAllocationSnapshot:
        row = CrmAllocationSnapshot(
            trade_date=trade_date, sequence=sequence, report_id=report_id, document=document
        )
        self.db.add(row)
        self.db.flush()
        return row

    def live_subscriptions(self) -> list[tuple[ClientSubscription, Model]]:
        return (
            self.db.query(ClientSubscription, Model)
            .join(Model, Model.id == ClientSubscription.model_id)
            .filter(Model.status == ModelStatus.LIVE, ClientSubscription.multiplier > 0)
            .all()
        )

    def assigned_accounts(self) -> list[ClientIbAccount]:
        return self.db.query(ClientIbAccount).filter(ClientIbAccount.ib_account.isnot(None)).all()

    def client_refs(self, user_ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
        rows = self.db.query(ClientProfile.user_id, ClientProfile.client_ref).filter(
            ClientProfile.user_id.in_(user_ids)
        )
        return dict(rows.all())

    def allotments_redemptions(self, user_ids: set[uuid.UUID]) -> list[ClientAllotmentRedemption]:
        return (
            self.db.query(ClientAllotmentRedemption)
            .filter(ClientAllotmentRedemption.user_id.in_(user_ids))
            .all()
        )

    def mandate_ok_users(self, user_ids: set[uuid.UUID]) -> set[uuid.UUID]:
        """Users whose onboarding is approved (active) and holds no expired document."""
        expired = self.db.query(OnboardingDocument.onboarding_id).filter(
            OnboardingDocument.status == DocStatus.EXPIRED
        )
        rows = (
            self.db.query(ClientOnboarding.user_id)
            .filter(
                ClientOnboarding.user_id.in_(user_ids),
                ClientOnboarding.status == OnboardingStatus.ACTIVE,
                ClientOnboarding.id.notin_(expired),
            )
            .all()
        )
        return {r[0] for r in rows}

    def snapshots_for_trade_date(
        self, trade_date: date
    ) -> list[tuple[CrmAllocationSnapshot, PcAllocationStatus | None]]:
        return (
            self.db.query(CrmAllocationSnapshot, PcAllocationStatus)
            .outerjoin(PcAllocationStatus, PcAllocationStatus.snapshot_id == CrmAllocationSnapshot.id)
            .filter(CrmAllocationSnapshot.trade_date == trade_date)
            .order_by(CrmAllocationSnapshot.created_at.desc(), CrmAllocationSnapshot.id.desc())
            .all()
        )
