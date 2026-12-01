# api-backend/app/libs/onboarding/schemas.py
from __future__ import annotations

import uuid
from datetime import date, datetime, time
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, EmailStr, Field

OnboardingStatus = Literal["initial", "reviewing", "pending_review", "active"]
OnboardingKind = Literal["initial", "renewal"]
DocStatus = Literal["not_started", "uploaded", "in_review", "verified", "pending", "expired"]
AllotRdmpStatus = Literal[
    "pending", "acknowledged", "awaiting_pm", "awaiting_co", "approved", "rejected"
]
AllotRdmpKind = Literal["allotment", "redemption"]


class BookAccount(BaseModel):
    """One stored client account. Lists on the wire are ordered dt, pt, inb."""

    book: Literal["dt", "pt", "inb"]
    account: str


class StartOnboardingReq(BaseModel):
    """POST /api/rm/onboardings body. `mgmt_fee`/`incentive_fee` are fractions
    (e.g. 0.015) -- the FE converts its '1.5%' display string before sending."""

    client_name: str
    email: EmailStr
    primary_phone: str
    address: str
    country_of_residence: str
    id_type: str
    id_number: str
    # One account per required book (dt, pt, inb). The set must match the model.
    accounts: dict[str, str]
    sw_account: str
    model_id: uuid.UUID
    units: Decimal  # -> onboarding.multiplier
    mgmt_fee: Decimal
    incentive_fee: Decimal
    kind: OnboardingKind = "initial"
    # ADMIN-only override (BE-4 follow-up): non-ADMIN callers always land on
    # themselves regardless of what's sent here -- see OnboardingService.start.
    assigned_rm_uid: str | None = None
    asst_rm_uid: str | None = None
    # 014 C-9: "Initial Cash Deposit" step-2 field -- request-only, consumed once
    # inside OnboardingService.start to resolve cash_deposit/ (client_portfolios dropped in 0055;
    # amount_in_trade is mock_money until the purge plan), then discarded. No column stores this raw figure.
    initial_cash_deposit: Decimal
    # Relationship-preference fields -- ClientProfile columns already exist from
    # a prior migration, just never exposed on this request DTO until now. All
    # optional; names match the ClientProfile column names 1:1 so they pass
    # straight through ClientService.onboard's **profile_fields kwarg spread.
    occupation: str | None = None
    date_of_birth: date | None = None
    anniversary: date | None = None
    spouse_name: str | None = None
    children: str | None = None
    personal_interests: str | None = None
    communication_preferences: str | None = None
    gift_hospitality_preferences: str | None = None
    relationship_notes: str | None = None


class RmOptionDTO(BaseModel):
    uid: str  # firebase_uid -- what ClientProfile.assigned_rm_uid stores
    name: str


class DocSpecDTO(BaseModel):
    """The 7 required-doc catalog itself, independent of any onboarding
    instance -- lets the FE render the doc list before an onboarding_id
    exists (e.g. the "Start Onboarding" wizard's Documents step)."""

    doc_type: str
    label: str
    required: bool


class DocumentDTO(BaseModel):
    doc_type: str
    label: str
    status: DocStatus
    filename: str | None
    required: bool
    periodic_review: bool
    reviewed_at: datetime | None
    expires_at: datetime | None
    can_reupload: bool  # server-computed: status in {not_started, uploaded, pending, expired}
    uploaded_by: str | None
    uploaded_at: datetime | None
    approved_at: datetime | None


class OnboardingDTO(BaseModel):
    """Widened 2026-07-20 (D-9/C-7) -- several fields are not 1:1 row
    projections: primary_phone/address/country_of_residence are joined from
    ClientProfile, assigned_rm is resolved from assigned_rm_uid, client_ref is
    formatted server-side from user_id. See service.py's _to_dto (BE-5)."""

    id: uuid.UUID
    user_id: uuid.UUID
    client_name: str
    email: str
    assigned_rm: str  # resolved display name, not the raw uid
    asst_rm: str | None  # resolved display name; None when no assistant RM is set
    client_ref: str  # e.g. "MEGA-0481" -- formatted from user_id, never stored
    primary_phone: str  # joined from ClientProfile
    address: str  # joined from ClientProfile
    country_of_residence: str  # joined from ClientProfile
    id_type: str  # -> client_onboardings.id_type
    id_number: str  # -> client_onboardings.id_number
    # Sourced from client_ib_accounts.ib_account for (user_id, model_id) book dt,
    # not from a client_onboardings column (dropped in migration 0034).
    client_ib: str
    # Every stored account for this client and model, ordered dt, pt, inb.
    accounts: list[BookAccount] = []
    sw_account: str  # -> client_onboardings.sw_account
    status: OnboardingStatus
    kind: OnboardingKind
    model_id: uuid.UUID
    model_name: str
    units: float
    mgmt_fee: float  # the agreed fee as captured at onboarding, echoed back
    incentive_fee: float
    verified_count: int
    required_count: int
    compl_note: str | None
    submitted_at: datetime | None
    decided_at: datetime | None
    created_at: datetime
    approved_by: str | None  # NEW (014 C-7) — resolved display name of users.authorized_by
    documents: list[DocumentDTO] = []  # present on detail, omitted (empty) on board list


class BoardDTO(BaseModel):
    initial: list[OnboardingDTO]
    reviewing: list[OnboardingDTO]
    pending_review: list[OnboardingDTO]
    active: list[OnboardingDTO]


class VerdictItem(BaseModel):
    doc_type: str
    verdict: Literal["valid", "issue"]


class VerdictBatchReq(BaseModel):
    """POST .../documents/verdicts body -- every document's verdict for one
    cycle, applied atomically (service.OnboardingService.verdict_batch)."""

    items: list[VerdictItem] = Field(min_length=1)


class ReprovisionReq(BaseModel):
    """POST .../reprovision body -- Compliance's ad-hoc "these documents must be
    re-provisioned" action on an ALREADY-ACTIVE client (service
    .OnboardingService.request_reprovision), independent of the renewal
    scheduler's periodic sweep. Compliance names the documents explicitly:
    an active client's documents are all `verified`, so there is no verdict
    pass to derive them from."""

    doc_types: list[str] = Field(min_length=1)
    note: str | None = None


class ResubmitReq(BaseModel):
    """POST .../request-resubmit body -- Compliance sending a package under
    review back to the RM/client. No doc_types: the documents to resubmit are
    exactly the ones verdict_batch already marked `issue`, so Compliance does
    not pick them a second time."""

    note: str | None = None


class SubmitAllotmentReq(BaseModel):
    client_id: uuid.UUID
    model_id: uuid.UUID
    multiplier: Decimal
    expected_cash_in: date | None = None
    mgmt_fee: Decimal | None = None
    incentive_fee: Decimal | None = None
    source_ticket_ref: str | None = None
    # New subscription only: one account per book in the model's required_books.
    # Add allotment leaves this unset; sending it is rejected.
    accounts: dict[str, str] | None = None


class SubmitRedemptionReq(BaseModel):
    client_id: uuid.UUID
    model_id: uuid.UUID
    multiplier: Decimal
    expected_cash_out: date | None = None
    emergent: bool = False
    source_ticket_ref: str | None = None


class RedemptionDecisionReq(BaseModel):
    verdict: Literal["approve", "reject"]
    reason: str | None = None


class AllotRdmptDTO(BaseModel):
    """agg_before/agg_after/expected_cash_in are snapshotted at insert time
    (DB B-3, Backend C-2), never recomputed live -- widened 2026-07-20 (D-9)."""

    id: uuid.UUID
    reference: str  # "AL-3F9A2C" -- UUID-derived, no sequence
    model_id: uuid.UUID
    model_name: str
    units: float
    amount: float  # units * model.model_size
    kind: AllotRdmpKind
    status: AllotRdmpStatus
    note: str | None
    agg_before: (
        float  # snapshot: sum(client_subscriptions.multiplier) for this model_id, before this row
    )
    agg_after: float  # snapshot: agg_before + units
    expected_cash_in: datetime | None  # snapshot: created_at + ONBOARDING_SETTLEMENT_DAYS
    rm: str
    created_at: datetime
    acknowledged_at: datetime | None
    # --- widened 2026-07-23 (proposal 016 addendum, BE-6): redemption approval /
    # emergent fields -- columns already existed (DB-2 + 016 gap-fix migration),
    # just never exposed on this DTO. Defaults mirror the DB: emergent's
    # server_default is false (never null); the other 4 are genuinely
    # nullable until a decision/emergent-flagged submit sets them.
    emergent: bool = False
    expected_cash_out: datetime | None = None
    decided_by: str | None = None
    decided_at: datetime | None = None
    reject_reason: str | None = None
    # --- widened 2026-07-27 (proposal 017, BE-4): True when a
    # transaction_details row exists for this allotment/redemption.
    has_transaction_detail: bool = False
    # Assigned accounts for this client and model, ordered dt, pt, inb.
    # Empty when none are stored.
    accounts: list[BookAccount] = []


class TransactionDetailRequest(BaseModel):
    """POST .../transaction-detail body (proposal 017 §4.1, BE-1). currency is
    kept as a plain str (not Literal/enum) -- validated against the fixed
    7-member set in the SERVICE layer (BE-2) so the wire type doesn't need a
    schema migration if the set widens later."""

    bank_account: str
    settlement_amount: Decimal
    transaction_date: date
    transaction_time: time
    currency: str
    reference_no: str | None = None


class TransactionDetailDTO(BaseModel):
    """Response DTO for both the POST (201) and GET (200) transaction-detail
    routes (proposal 017 §4.1). settlement_amount is float only at this DTO
    boundary -- Decimal end-to-end in service/repository."""

    id: uuid.UUID
    allotment_id: uuid.UUID
    bank_account: str
    settlement_amount: float
    transaction_date: date
    transaction_time: time
    currency: str
    reference_no: str | None
    filed_by: str
    filed_at: datetime


class SubscriptionDTO(BaseModel):
    model_id: uuid.UUID
    model_name: str
    units: float
    client_ib: str | None


class ClientEventDTO(BaseModel):
    id: uuid.UUID
    category: str
    title: str
    body: str
    created_at: datetime


class ClientSubscriptionRowDTO(BaseModel):
    """014 D (BE-9): one client_subscriptions row, joined to its model, with
    fee overrides resolved to their effective (read-time) values."""

    model_id: uuid.UUID
    model_name: str
    units: Decimal
    mgmt_fee: Decimal  # effective = override ?? Model default
    incentive_fee: Decimal  # effective = override ?? Model default
    accounts: list[BookAccount]  # ordered dt, pt, inb; empty when none are stored
    amount: Decimal  # = units * model.model_size -- mirrors AllotRdmptDTO.amount


class ClientSubscriptionsDTO(BaseModel):
    client_id: uuid.UUID
    client_name: str
    subscriptions: list[ClientSubscriptionRowDTO]


class ContactLogEntryDTO(BaseModel):
    id: uuid.UUID
    topic: str
    channel: str
    occurred_at: datetime
    description: str
    interest: str | None
    complaint: str | None
    follow_up: str | None
    logged_by: str  # resolved display name, not the raw firebase_uid
    doc_filename: str | None
    doc_size_bytes: int | None
    created_at: datetime
