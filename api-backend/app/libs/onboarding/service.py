# api-backend/app/libs/onboarding/service.py
from __future__ import annotations

import io
import os
import uuid
import zipfile
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import BinaryIO

from fastapi import HTTPException, UploadFile, status
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.storage import Bucket, client_folder, get_storage
from app.libs import client_ib_accounts
from app.libs.clients.service import ClientService
from app.libs.identity.mailer import send_set_password_email
from app.libs.identity.service import FirebaseIdentityService
from app.libs.onboarding.compliance_doc_config import REQUIRED_DOCS, get_doc_spec
from app.libs.onboarding.repository import OnboardingRepository
from app.libs.onboarding.schemas import (
    AllotRdmptDTO,
    BoardDTO,
    ClientEventDTO,
    ClientSubscriptionRowDTO,
    ClientSubscriptionsDTO,
    ContactLogEntryDTO,
    DocSpecDTO,
    DocumentDTO,
    OnboardingDTO,
    RedemptionDecisionReq,
    ReprovisionReq,
    ResubmitReq,
    BookAccount,
    RmOptionDTO,
    StartOnboardingReq,
    SubmitAllotmentReq,
    SubmitRedemptionReq,
    SubscriptionDTO,
    TransactionDetailDTO,
    TransactionDetailRequest,
    VerdictBatchReq,
)
from app.libs.users.repository import AdminProfileRepository
from app.models.onboarding import (
    AllotRdmpKind,
    AllotRdmpStatus,
    ClientAllotmentRedemption,
    ClientContactLog,
    ClientOnboarding,
    ClientTicket,
    DocStatus,
    OnboardingDocument,
    OnboardingKind,
    OnboardingStatus,
    TicketStatus,
    TransactionDetail,
)
from app.models.pm import ClientIbAccount, ClientSubscription, Model
from app.models.users import AccountStatus, AdminRole, ClientProfile, Portal, User
from app.utils.filenames import fix_mojibake_filename
from app.utils.uploads import validate_upload

_CAN_REUPLOAD_STATUSES = {"not_started", "uploaded", "expired", "pending"}
_EDITABLE_STATUSES = {OnboardingStatus.INITIAL, OnboardingStatus.PENDING_REVIEW}

# Same feature-local-tunable convention as SOP_MAX_UPLOAD_BYTES (sop/service.py).
KYC_MAX_UPLOAD_BYTES = int(os.getenv("KYC_MAX_UPLOAD_BYTES", str(10 * 1024 * 1024)))
CONTACT_LOG_MAX_UPLOAD_BYTES = int(
    os.getenv("CONTACT_LOG_MAX_UPLOAD_BYTES", str(25 * 1024 * 1024))
)

# Extension -> server-decided MIME. Client-supplied content_type is ignored.
_KYC_CONTENT_TYPES = {
    ".pdf": "application/pdf",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".png": "image/png",
}
_CONTACT_LOG_CONTENT_TYPES = {
    **_KYC_CONTENT_TYPES,
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    ".msg": "application/vnd.ms-outlook",
    ".eml": "message/rfc822",
}

# Widened 2026-07-20 (D-9/C-7): settlement lag used to compute
# client_allotment_redemptions.expected_cash_in at approve. Same os.getenv(...)
# convention as onboarding/scheduler.py's _RENEWAL_LOOKAHEAD_DAYS.
ONBOARDING_SETTLEMENT_DAYS = max(0, int(os.getenv("ONBOARDING_SETTLEMENT_DAYS", "5")))

# BE-3 (D-2): redemptions strictly above this amount require Compliance
# approval in addition to PM's.
_REDEMPTION_CO_THRESHOLD = Decimal("300000")

# 017 BE-2: fixed currency set transaction details may settle in -- kept off
# the request DTO (plain `str`, see schemas.py) so this list can widen later
# without a wire-schema migration.
_VALID_CURRENCIES = {"USD", "CHF", "AUD", "GBP", "EUR", "CAD", "HKD"}

# 017 BE-2: per-kind status a row must be in before RM can file settlement
# details -- allotments are filed once PM has acknowledged them, redemptions
# once fully approved.
_SETTLEMENT_ELIGIBLE_STATUS = {
    AllotRdmpKind.ALLOTMENT: AllotRdmpStatus.ACKNOWLEDGED,
    AllotRdmpKind.REDEMPTION: AllotRdmpStatus.APPROVED,
}

# BE-13: Numeric(9, 6) -- the DB's own scale for mgmt_fee/incentive_fee.
_FEE_Q = Decimal("0.000001")


def _same_fee(a: Decimal | float | None, b: Decimal | float | None) -> bool:
    """True when two fees are the same at the column's 6-dp scale.
    Both operands are DECIMAL FRACTIONS (impl doc 020 §7.1(a)); mixing a float
    DTO value with a Decimal column value is what makes the naive `==`
    unreliable."""
    if a is None or b is None:
        return a is b
    return Decimal(str(a)).quantize(_FEE_Q) == Decimal(str(b)).quantize(_FEE_Q)


def _units(multiplier: Decimal | int | float) -> str:
    """A unit count for client-facing event text: the stored multiplier carries
    the column's 10-dp scale, so 1.0000000000 -> "1" and 2.5000000000 -> "2.5"."""
    return f"{Decimal(str(multiplier)).normalize():f}"


class OnboardingService:
    def __init__(self, db: Session) -> None:
        self.db = db
        self.repo = OnboardingRepository(db)

    # ---- ticket <-> allotment linking (018 follow-up) ----------------------
    def _link_ticket_if_requested(
        self, allotment: ClientAllotmentRedemption, source_ticket_ref: str | None
    ) -> None:
        if not source_ticket_ref:
            return
        ticket = self.db.query(ClientTicket).filter_by(reference=source_ticket_ref).one_or_none()
        # scoped 404 (same message as unknown): a ticket belonging to another
        # client must not be linkable, nor distinguishable from a missing one
        if ticket is None or ticket.user_id != allotment.user_id:
            raise HTTPException(
                status.HTTP_404_NOT_FOUND, f"Unknown ticket reference: {source_ticket_ref}"
            )
        ticket.linked_allotment_id = allotment.id

    def _linked_ticket(self, allotment_id: uuid.UUID) -> ClientTicket | None:
        return self.db.query(ClientTicket).filter_by(linked_allotment_id=allotment_id).one_or_none()

    def _guard_against_rm_decline(self, allotment_id: uuid.UUID) -> None:
        ticket = self._linked_ticket(allotment_id)
        if ticket is not None and ticket.status == TicketStatus.DECLINED:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "This request was already declined by the RM"
            )

    # ---- RM: start / documents / submit -----------------------------------
    def start(
        self,
        req: StartOnboardingReq,
        *,
        caller_uid: str,
        identity: FirebaseIdentityService,
        settings,
    ) -> OnboardingDTO:
        """Delegates client(user+profile) creation to the EXISTING ClientService.onboard
        path (proposal § Layer 2 §A) -- this method adds only the onboarding
        cycle + 7 doc rows on top, inside its own commit."""
        # All of the checks below run BEFORE ClientService.onboard, which
        # COMMITS the client user + profile and creates a Firebase identity --
        # a raise after that point would orphan both (nothing rolls them
        # back). Order matters: model lookup before the IB check, so an
        # unknown model_id is reported as such rather than as a format error.
        model = self.db.get(Model, req.model_id)
        if model is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown model_id")
        # 014 C-9: AUM-floor check -- validated up front so a 422 here leaves
        # no client_onboardings/onboarding_documents/users/client_profiles row
        # behind (no rollback dance needed). Unit 13: client_portfolios (dropped in 0055) is no
        # longer seeded from these locals -- they survive purely as guard
        # inputs, not because anything downstream still persists them.
        amount_in_trade = req.units * (model.model_size or Decimal("0"))
        cash_deposit = req.initial_cash_deposit - amount_in_trade
        if cash_deposit < 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Initial cash deposit must cover at least the subscribed amount in trade",
            )
        # Same reason: create_cycle -> client_ib_accounts.ensure would raise on
        # a duplicate/malformed account only AFTER the client exists. This is
        # the pre-flight; ensure() re-checks at the real write. user_id is
        # still unknown, so a stored account cannot be treated as this client's.
        chosen = self._validate_subscription_accounts(
            user_id=None, model=model, accounts=req.accounts
        )

        client_service = ClientService(self.db)
        staged_user, _invite_link = client_service.onboard(
            caller_uid=caller_uid,
            email=req.email,
            name=req.client_name,
            assigned_rm_uid=self._resolve_rm_override(req.assigned_rm_uid, caller_uid=caller_uid),
            asst_rm_uid=req.asst_rm_uid,
            identity=identity,
            settings=settings,
            primary_phone=req.primary_phone,
            address=req.address,
            country_of_residence=req.country_of_residence,
            occupation=req.occupation,
            date_of_birth=req.date_of_birth,
            anniversary=req.anniversary,
            spouse_name=req.spouse_name,
            children=req.children,
            personal_interests=req.personal_interests,
            communication_preferences=req.communication_preferences,
            gift_hospitality_preferences=req.gift_hospitality_preferences,
            relationship_notes=req.relationship_notes,
        )
        try:
            onboarding = self.repo.create_cycle(
                user_id=staged_user.id,
                model_id=req.model_id,
                units=req.units,
                mgmt_fee=req.mgmt_fee,
                incentive_fee=req.incentive_fee,
                accounts=dict(chosen),
                sw_account=req.sw_account,
                id_type=req.id_type,
                id_number=req.id_number,
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._to_dto(onboarding, with_documents=True)

    def _is_admin(self, caller_uid: str) -> bool:
        caller = self.db.query(User).filter(User.firebase_uid == caller_uid).one_or_none()
        profile = AdminProfileRepository(self.db).get_by_user_id(caller.id) if caller else None
        return profile is not None and profile.role == AdminRole.ADMIN

    def _resolve_rm_override(self, requested_rm_uid: str | None, *, caller_uid: str) -> str:
        """ADMIN-only "Assigned RM" override: any other role gets pinned to
        itself no matter what the request body claims (defence in depth --
        the FE only offers other RMs to ADMIN, but the API can't trust that)."""
        if not requested_rm_uid or not self._is_admin(caller_uid):
            return caller_uid
        return requested_rm_uid

    def doc_specs(self) -> list[DocSpecDTO]:
        return [DocSpecDTO(doc_type=d.key, label=d.label, required=d.required) for d in REQUIRED_DOCS]

    def rm_options(self) -> list[RmOptionDTO]:
        """Every RM-role admin. Feeds both the "Assigned RM" override picker
        (ADMIN-only -- _resolve_rm_override still pins any other caller to
        themselves server-side regardless of what this list offers) and the
        "Assistant RM" picker (any RM may name any other RM as assistant, no
        override gate)."""
        return [RmOptionDTO(uid=uid, name=name) for uid, name in self.repo.list_rm_options()]

    def _client_folder(self, user_id: uuid.UUID, *, bucket: Bucket) -> str:
        """BE-8: the one per-client folder name, shared by the KYC and
        contact-log call sites -- both route through app.core.storage.client_folder
        so the same client lands in the same-named directory in either bucket."""
        profile = (
            self.db.query(ClientProfile).filter(ClientProfile.user_id == user_id).one_or_none()
        )
        user = self.db.get(User, user_id)
        assert user is not None
        name = (profile.name if profile else None) or ""
        return client_folder(name, user.firebase_uid, bucket=bucket)

    def upload_document(
        self,
        onboarding_id: uuid.UUID,
        doc_type: str,
        *,
        stream: BinaryIO,
        filename: str,
        content_type: str | None,
        caller_uid: str,
    ) -> DocumentDTO:
        onboarding = self._require_onboarding(onboarding_id)
        if onboarding.status not in _EDITABLE_STATUSES:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Documents cannot be uploaded while the cycle is under review or active",
            )
        doc = self._require_document(onboarding_id, doc_type)
        if doc.status not in _CAN_REUPLOAD_STATUSES:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Document cannot be reuploaded in its current status"
            )
        # After the status guards above so their 409/403 keep precedence.
        content_type, size = validate_upload(
            filename, stream, types=_KYC_CONTENT_TYPES, max_bytes=KYC_MAX_UPLOAD_BYTES
        )
        storage_key = get_storage(Bucket.KYC).save(
            stream,
            suggested_name=filename,
            content_type=content_type,
            subdir=self._client_folder(onboarding.user_id, bucket=Bucket.KYC),
        )
        self.repo.upload_document(
            doc,
            storage_key=storage_key,
            filename=filename,
            content_type=content_type,
            size_bytes=size,
            uploaded_by=caller_uid,
        )
        self.db.commit()
        return self._doc_to_dto(doc)

    def submit(self, onboarding_id: uuid.UUID) -> OnboardingDTO:
        onboarding = self._require_onboarding(onboarding_id)
        if onboarding.status not in _EDITABLE_STATUSES:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Cycle has already been submitted or decided"
            )
        docs = self.repo.documents_for(onboarding_id)
        missing = [
            d
            for d in docs
            if get_doc_spec(d.doc_type).required and d.status in ("not_started", "pending")
        ]
        if missing:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "All required documents must be uploaded before submitting",
            )

        onboarding.status = OnboardingStatus.REVIEWING
        onboarding.submitted_at = datetime.utcnow()
        self.repo.bump_all_to_in_review(onboarding_id)
        self.db.commit()
        return self._to_dto(onboarding, with_documents=True)

    # ---- Compliance: verdict / approve -------------------------------------
    def verdict_batch(
        self, onboarding_id: uuid.UUID, req: VerdictBatchReq, *, reviewer_uid: str
    ) -> list[DocumentDTO]:
        """Every document verdict for one cycle, applied atomically -- the
        batch rework `verdict()` used to lack: one 409/404/422 check pass
        BEFORE any write, then one commit for the whole set (mirrors
        approve()'s try/commit/except-rollback shape) so a bad item never
        leaves the package half-reviewed."""
        onboarding = self._require_onboarding(onboarding_id)
        if onboarding.status != "reviewing":
            raise HTTPException(status.HTTP_409_CONFLICT, "Cycle is not under review")

        doc_types = [item.doc_type for item in req.items]
        if len(set(doc_types)) != len(doc_types):
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Duplicate doc_type in batch")
        # 404s before any write:
        docs = [self._require_document(onboarding_id, dt) for dt in doc_types]

        try:
            for doc, item in zip(docs, req.items):
                # verdict="issue" lands the doc on PENDING, which already means
                # "needs (re)upload" and is already in _CAN_REUPLOAD_STATUSES --
                # so there is no separate reset step to run afterwards.
                new_status = DocStatus.VERIFIED if item.verdict == "valid" else DocStatus.PENDING
                self.repo.set_verdict(doc, status=new_status, reviewed_by=reviewer_uid)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return [self._doc_to_dto(doc) for doc in docs]

    def approve(
        self,
        onboarding_id: uuid.UUID,
        *,
        compliance_uid: str,
        identity: FirebaseIdentityService,
        settings: Settings,
    ) -> OnboardingDTO:
        """Atomic, kind-branched. See § Layer 2 §B / §C-2. Single commit for the
        whole branch; any failure rolls back the entire set of writes.

        BE-20 (019 § Layer 2 C-8/D-6a): strictly AFTER that commit succeeds, and
        only on the `initial` branch, queue the client's set-password email --
        never inside the transaction, never on a renewal, never if the commit
        itself failed (the `except` re-raises before reaching this point)."""
        onboarding = self._require_onboarding(onboarding_id)
        if onboarding.status != "reviewing":
            raise HTTPException(status.HTTP_409_CONFLICT, "Cycle is not under review")
        docs = self.repo.documents_for(onboarding_id)
        unverified = [
            d for d in docs if get_doc_spec(d.doc_type).required and d.status != "verified"
        ]
        if unverified:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "Every required document must be verified before approval"
            )

        is_initial = onboarding.kind == OnboardingKind.INITIAL
        try:
            if is_initial:
                self._approve_initial(onboarding, compliance_uid=compliance_uid)
            else:  # "renewal"
                self._approve_renewal(onboarding)
            onboarding.status = OnboardingStatus.ACTIVE
            onboarding.decided_at = datetime.utcnow()
            onboarding.compl_note = None
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise

        if is_initial:
            display = self.repo.display_fields(onboarding)
            send_set_password_email(
                to=display.email, portal=Portal.CLIENT, settings=settings
            )
        return self._to_dto(onboarding, with_documents=True)

    def _approve_initial(self, onboarding: ClientOnboarding, *, compliance_uid: str) -> None:
        """(1) READ agg_before -- MUST happen before the client_subscriptions
        upsert below (widened 2026-07-20, C-2/C-7): reading it after would
        double-count this client's own new row; (2) upsert client_subscriptions
        w/ fee-override compare-and-set (C-5); (3) insert
        client_allotment_redemptions (pending, kind=allotment,
        agg_before/agg_after/expected_cash_in snapshotted here); (4)
        users.status -> active; (5) insert client_events row.
        source_onboarding_id UNIQUE is the DB-enforced guarantee (DB B-3) --
        this method does not itself re-check for a prior allotment; a bug here
        surfaces as an IntegrityError, not a silent duplicate."""
        model = self.db.get(Model, onboarding.model_id)
        assert model is not None
        mgmt_override = (
            None if _same_fee(model.mgmt_fee, onboarding.mgmt_fee) else onboarding.mgmt_fee
        )
        incentive_override = (
            None
            if _same_fee(model.incentive_fee, onboarding.incentive_fee)
            else onboarding.incentive_fee
        )

        # ORDERING: read before upsert -- see docstring.
        agg_before = self.repo.sum_subscription_multiplier(onboarding.model_id)
        agg_after = agg_before + onboarding.multiplier
        expected_cash_in = datetime.utcnow() + timedelta(days=ONBOARDING_SETTLEMENT_DAYS)

        self.repo.upsert_subscription(
            user_id=onboarding.user_id,
            model_id=onboarding.model_id,
            multiplier=onboarding.multiplier,
            mgmt_fee_override=mgmt_override,
            incentive_fee_override=incentive_override,
        )
        self.repo.create_allotment(
            user_id=onboarding.user_id,
            model_id=onboarding.model_id,
            multiplier=onboarding.multiplier,
            source_onboarding_id=onboarding.id,
            agg_before=agg_before,
            agg_after=agg_after,
            expected_cash_in=expected_cash_in,
        )
        user = self.db.get(User, onboarding.user_id)
        assert user is not None
        user.status = AccountStatus.ACTIVE
        user.authorized_by = compliance_uid
        self.repo.create_event(
            user_id=onboarding.user_id,
            category="Account Notification",
            title="Subscription active",
            body=f"Your subscription to {model.name} is now active.",
        )

    def _approve_renewal(self, onboarding: ClientOnboarding) -> None:
        """No subscription/allotment/users.status writes -- see § Layer 2 §B:
        a renewal re-verifies documents, it does not re-allot or re-activate."""
        self.repo.create_event(
            user_id=onboarding.user_id,
            category="Account Notification",
            title="Periodic review complete",
            body="Your periodic KYC review is complete.",
        )

    # ---- Scheduler hook (BE-7 calls this) ----------------------------------
    def reopen_for_renewal(
        self,
        user_id: uuid.UUID,
        *,
        due_docs: list[OnboardingDocument],
        reason: str,
    ) -> None:
        """The scheduler's periodic sweep (BE-7 calls this), keyed by user_id and
        carrying its own duplicate guard. Kept deliberately separate from
        Compliance's request_resubmit / request_reprovision below even though the
        three overlap: this one is a review-clock event, not a decision, and its
        caller has no onboarding_id in hand. See _reopen_for_docs' docstring."""
        onboarding = self.repo.get_by_user_id(user_id)
        if onboarding is None or onboarding.status != "active":
            return  # duplicate guard -- a row already off "active" has a renewal in flight
        onboarding.kind = OnboardingKind.RENEWAL
        onboarding.status = OnboardingStatus.PENDING_REVIEW
        onboarding.compl_note = reason
        for doc in due_docs:
            self.repo.flag_pending_upload(doc)
        labels = ", ".join(sorted({get_doc_spec(doc.doc_type).label for doc in due_docs}))
        self.repo.create_event(
            user_id=onboarding.user_id,
            category="Account Notification",
            title="KYC renewal required",
            body=f"Your {labels} is due for renewal. Please upload an updated document.",
        )
        self.db.commit()

    # ---- Compliance: send documents back for (re)upload ---------------------
    # Two business contexts, one idea: a package under review with document
    # issues (request_resubmit, cycle `reviewing`) and an active client asked to
    # re-provision ad hoc (request_reprovision, cycle `active`). Neither is a
    # rejection -- nobody is declined from onboarding; the package comes back.
    def _reopen_for_docs(
        self,
        onboarding: ClientOnboarding,
        docs: list[OnboardingDocument],
        *,
        note: str | None,
        event_title: str,
        event_body: str,
    ) -> None:
        """Shared tail of request_resubmit / request_reprovision: flag these
        documents for re-upload and push the cycle back to pending_review.

        Deliberately NOT shared with reopen_for_renewal above -- that one is the
        scheduler's hook: keyed by user_id, carrying its own duplicate guard and
        its own kind flip, called from a different business context. Keeping them
        separate is the point, not an oversight."""
        onboarding.status = OnboardingStatus.PENDING_REVIEW
        onboarding.decided_at = datetime.utcnow()
        onboarding.compl_note = note
        for doc in docs:
            self.repo.flag_pending_upload(doc)
        self.repo.create_event(
            user_id=onboarding.user_id,
            category="Account Notification",
            title=event_title,
            body=event_body,
        )
        self.db.commit()

    def request_resubmit(
        self, onboarding_id: uuid.UUID, req: ResubmitReq, *, requested_by: str
    ) -> OnboardingDTO:
        """Replaces the old `reject()`: a package under review whose documents
        have issues goes back to the RM/client for a corrected submission, it
        does not leave the CRM. The documents to resubmit are exactly the ones
        verdict_batch just marked `issue` (i.e. now on PENDING), so -- unlike
        request_reprovision -- there is no explicit doc_types list to supply."""
        onboarding = self._require_onboarding(onboarding_id)
        if onboarding.status != OnboardingStatus.REVIEWING:
            raise HTTPException(status.HTTP_409_CONFLICT, "Cycle is not under review")
        docs = self.repo.documents_for(onboarding_id)
        # Mirrors approve()'s all-verified precondition. Without it, a still
        # IN_REVIEW doc would land in pending_review while IN_REVIEW is NOT in
        # _CAN_REUPLOAD_STATUSES -- permanently stuck. That is the exact bug the
        # deleted reset_non_verified_for_reupload was papering over; this
        # precondition fixes it at the root instead.
        if any(d.status == DocStatus.IN_REVIEW for d in docs):
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Every document must have a verdict before requesting a resubmission",
            )
        flagged = [d for d in docs if d.status == DocStatus.PENDING]
        if not flagged:
            raise HTTPException(
                status.HTTP_409_CONFLICT, "No document has been flagged for resubmission"
            )

        requester = self.repo._resolve_uid_to_display_name(requested_by) or requested_by
        labels = ", ".join(get_doc_spec(d.doc_type).label for d in flagged)
        note = f"Compliance ({requester}) requested a resubmission of: {labels}"
        if req.note:
            note += f" -- {req.note}"
        self._reopen_for_docs(
            onboarding,
            flagged,
            note=note,
            event_title="Documents need resubmission",
            event_body=(
                f"Your {labels} could not be verified. "
                "Please upload a corrected document."
            ),
        )
        return self._to_dto(onboarding, with_documents=True)

    def request_reprovision(
        self, onboarding_id: uuid.UUID, req: ReprovisionReq, *, requested_by: str
    ) -> OnboardingDTO:
        """Compliance's on-demand counterpart to the scheduler's
        reopen_for_renewal above: reopens an ACTIVE client for renewal
        instantly, for any set of documents -- not just ones the review clock
        already flagged. It KEEPS an explicit `doc_types` selection because an
        active client's documents are all `verified`: there is no verdict pass
        to derive the set from, unlike request_resubmit above.

        ponytail: `requested_by` isn't stamped onto a column of its own --
        it rides along in the client_events body text below. Upgrade to a real
        admin_audit_events row (app/models/access.py) if a queryable "who
        requested this" trail is ever needed."""
        onboarding = self._require_onboarding(onboarding_id)
        if onboarding.status != OnboardingStatus.ACTIVE:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                "Only an active client can be sent back for reprovision",
            )
        doc_types = list(dict.fromkeys(req.doc_types))  # de-dup, preserve order
        # 404s before any write:
        docs = [self._require_document(onboarding_id, dt) for dt in doc_types]

        requester = self.repo._resolve_uid_to_display_name(requested_by) or requested_by
        labels = ", ".join(get_doc_spec(d.doc_type).label for d in docs)
        note = f"Compliance ({requester}) requested re-provision of: {labels}"
        if req.note:
            note += f" -- {req.note}"
        onboarding.kind = OnboardingKind.RENEWAL
        self._reopen_for_docs(
            onboarding,
            docs,
            note=note,
            event_title="KYC renewal required",
            event_body=f"Your {labels} is due for renewal. Please upload an updated document.",
        )
        return self._to_dto(onboarding, with_documents=True)

    # ---- Board / list reads -------------------------------------------------
    def board(self, *, role: AdminRole, rm_uid: str) -> BoardDTO:
        buckets = self.repo.board(role, rm_uid)
        return BoardDTO(**{k: [self._to_dto(o) for o in v] for k, v in buckets.items()})

    def compliance_queue(self) -> list[OnboardingDTO]:
        return [self._to_dto(o, with_documents=True) for o in self.repo.compliance_queue()]

    def detail(self, onboarding_id: uuid.UUID) -> OnboardingDTO:
        return self._to_dto(self._require_onboarding(onboarding_id), with_documents=True)

    def detail_by_client(self, client_id: uuid.UUID) -> OnboardingDTO:
        """014 C-8: RM-scoped by-client lookup -- 404 (not 500) for a client
        with no client_onboardings row (the pre-013 bare POST /rm/clients path)."""
        onboarding = self.repo.get_by_user_id(client_id)
        if onboarding is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Client has no onboarding cycle")
        return self._to_dto(onboarding, with_documents=True)

    def download_document(
        self, onboarding_id: uuid.UUID, doc_type: str
    ) -> tuple[BinaryIO, str, str | None]:
        doc = self._require_document(onboarding_id, doc_type)
        if doc.storage_key is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No file uploaded for this document")
        stream = get_storage(Bucket.KYC).open(doc.storage_key)
        return stream, doc.filename or doc.doc_type, doc.content_type

    def download_all_documents(self, onboarding_id: uuid.UUID) -> tuple[BinaryIO, str]:
        docs = [d for d in self.repo.documents_for(onboarding_id) if d.storage_key]
        if not docs:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No documents have been uploaded yet")
        onboarding = self._require_onboarding(onboarding_id)
        display = self.repo.display_fields(onboarding)
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for doc in docs:
                assert doc.storage_key is not None  # filtered above
                with get_storage(Bucket.KYC).open(doc.storage_key) as fh:
                    zf.writestr(f"{doc.doc_type}_{doc.filename or doc.doc_type}", fh.read())
        buf.seek(0)
        return buf, f"{display.client_name or 'client'}_kyc_docs.zip"


    def free_accounts(self, model_id: uuid.UUID) -> list[str]:
        """U accounts configured under this model's master and not already
        stored on any client_ib_accounts row. Empty when the model has no
        master, so the pool the form would draw from is empty."""
        from app.libs.trade_models.service import _configured_masters

        model = self.db.get(Model, model_id)
        if model is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Model not found")
        master = model.master_ib_account
        if not master:
            return []
        assigned = {
            account.strip().upper()
            for (account,) in self.db.query(ClientIbAccount.ib_account)
            .filter(ClientIbAccount.ib_account.isnot(None))
            .all()
            if account
        }
        free: list[str] = []
        seen: set[str] = set()
        for account in _configured_masters().get(master, []):
            normalized = account.strip().upper()
            if not normalized or normalized in seen or normalized in assigned:
                continue
            seen.add(normalized)
            free.append(normalized)
        return free

    def _validate_subscription_accounts(
        self,
        *,
        user_id: uuid.UUID | None,
        model: Model,
        accounts: dict[str, str] | None,
    ) -> list[tuple[str, str]]:
        """Check one account per required book without writing. The set must
        match the model exactly. Pass user_id when the client already exists
        so a resubscribe can re-assert its own account; a new onboarding has
        no user yet, so any stored account is a conflict."""
        from app.libs.trade_models.service import _configured_masters

        stored = list(model.required_books or [])
        required = [book for book in client_ib_accounts.BOOKS if book in set(stored)]
        if not stored or not required or any(book not in client_ib_accounts.BOOKS for book in stored):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Model required books are not configured",
            )
        if not model.master_ib_account:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "This model has no master account",
            )
        if accounts is None:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "A new subscription needs an account for every required book",
            )
        if set(accounts) != set(required):
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "Accounts must match the model's required books ("
                + ", ".join(required)
                + ")",
            )
        pool = {
            item.strip().upper()
            for item in _configured_masters().get(model.master_ib_account, [])
            if item
        }
        chosen: list[tuple[str, str]] = []
        seen: set[str] = set()
        for book in required:
            account = client_ib_accounts.check(
                self.db,
                accounts[book],
                book=book,
                user_id=user_id,
                model_id=model.id,
            )
            if account in seen:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    f"Account {account} is used for more than one book",
                )
            if account not in pool:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    f"Account {account} is not configured under {model.master_ib_account}",
                )
            seen.add(account)
            chosen.append((book, account))
        return chosen

    def _bind_new_subscription_accounts(
        self,
        *,
        user_id: uuid.UUID,
        model: Model,
        accounts: dict[str, str] | None,
    ) -> None:
        """Write one permanent account per required book. The set must match
        the model exactly. A resubscribe that finds the same account already
        stored inherits it; a different account for that book is a 409."""
        chosen = self._validate_subscription_accounts(
            user_id=user_id, model=model, accounts=accounts
        )
        for book, account in chosen:
            client_ib_accounts.ensure(
                self.db,
                user_id=user_id,
                model_id=model.id,
                book=book,
                account=account,
            )

    # ---- RM/PM: allotment submission (BE-2) --------------------------------
    def submit_allotment(self, req: SubmitAllotmentReq) -> AllotRdmptDTO:
        """Mirrors _approve_initial (service.py:242) without the onboarding
        ceremony: no compliance gate, no users.status change, no document checks."""
        model = self.db.get(Model, req.model_id)
        if model is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown model_id")
        client = self.db.get(User, req.client_id)
        if client is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown client")
        # The FE sends `parseFloat(multiplier) || 0`, so an unparseable field
        # arrives as 0 and a negative one would DECREMENT the subscription
        # (:538 is a bare `+`) and reverse-shift the portfolio. Mirrors
        # submit_redemption's own positivity guard.
        if req.multiplier <= 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Allotment units must be positive"
            )

        existing = self.db.get(ClientSubscription, (req.client_id, req.model_id))
        # Snapshot BEFORE upsert_subscription runs: it mutates this same
        # identity-mapped row in place (get-then-set on the composite PK), so
        # `existing.multiplier` would read back as the NEW value, not the
        # pre-upsert one, if checked after line 559 below.
        # ORDERING: read agg_before BEFORE the upsert -- same constraint as
        # _approve_initial (double-counts this client's own row otherwise).
        agg_before = self.repo.sum_subscription_multiplier(req.model_id)

        if existing is None:
            new_multiplier = req.multiplier  # new-subscription mode
            mgmt_override = None if _same_fee(model.mgmt_fee, req.mgmt_fee) else req.mgmt_fee
            incentive_override = (
                None if _same_fee(model.incentive_fee, req.incentive_fee) else req.incentive_fee
            )
        else:
            new_multiplier = existing.multiplier + req.multiplier  # D-4: additive
            mgmt_override = existing.mgmt_fee_override
            incentive_override = existing.incentive_fee_override

        agg_after = agg_before + req.multiplier

        try:
            self.repo.upsert_subscription(
                user_id=req.client_id,
                model_id=req.model_id,
                multiplier=new_multiplier,
                mgmt_fee_override=mgmt_override,
                incentive_fee_override=incentive_override,
            )
            if existing is None:
                self._bind_new_subscription_accounts(
                    user_id=req.client_id, model=model, accounts=req.accounts
                )
            elif req.accounts is not None:
                raise HTTPException(
                    status.HTTP_422_UNPROCESSABLE_ENTITY,
                    "Add allotment does not accept accounts",
                )
            allotment = self.repo.create_allotment(
                user_id=req.client_id,
                model_id=req.model_id,
                multiplier=req.multiplier,  # the submitted delta, not new_multiplier
                agg_before=agg_before,
                agg_after=agg_after,
                kind=AllotRdmpKind.ALLOTMENT,
                status=AllotRdmpStatus.PENDING,
                note="allotment",
                expected_cash_in=(
                    datetime.combine(req.expected_cash_in, datetime.min.time())
                    if req.expected_cash_in
                    else None
                ),
            )
            self._link_ticket_if_requested(allotment, req.source_ticket_ref)
            self.repo.create_event(
                user_id=req.client_id,
                category="Account Notification",
                title="Allotment submitted",
                body=f"An allotment of {_units(req.multiplier)} unit(s) in {model.name} was submitted.",
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._allotment_to_dto(allotment)

    # ---- RM: transaction-detail filing (proposal 017, BE-2) ----------------
    def file_transaction_detail(
        self, allotment_id: uuid.UUID, req: TransactionDetailRequest, *, filed_by: str
    ) -> TransactionDetailDTO:
        row = self.repo.get_allotment(allotment_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown allotment/redemption")
        if row.status != _SETTLEMENT_ELIGIBLE_STATUS[row.kind]:
            raise HTTPException(
                status.HTTP_403_FORBIDDEN,
                "Transaction details can only be filed for a confirmed allotment "
                "or an approved redemption",
            )
        if self.repo.get_transaction_detail(allotment_id) is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "Transaction details already filed")
        if req.currency not in _VALID_CURRENCIES:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unsupported currency")
        if req.settlement_amount <= 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Settlement amount must be positive"
            )

        try:
            detail = self.repo.create_transaction_detail(
                allotment_id=allotment_id,
                bank_account=req.bank_account,
                settlement_amount=req.settlement_amount,
                transaction_date=req.transaction_date,
                transaction_time=req.transaction_time,
                currency=req.currency,
                reference_no=req.reference_no,
                filed_by=filed_by,
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._transaction_detail_to_dto(detail)

    # ---- RM: transaction-detail retrieval (proposal 017, BE-3) -------------
    def get_transaction_detail(self, allotment_id: uuid.UUID) -> TransactionDetailDTO:
        row = self.repo.get_allotment(allotment_id)
        if row is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown allotment/redemption")
        detail = self.repo.get_transaction_detail(allotment_id)
        if detail is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No transaction details filed yet")
        return self._transaction_detail_to_dto(detail)

    def _needs_co(self, amount: Decimal) -> bool:
        return amount > _REDEMPTION_CO_THRESHOLD

    # ---- RM/PM: redemption submission (BE-3) -------------------------------
    def submit_redemption(self, req: SubmitRedemptionReq) -> AllotRdmptDTO:
        model = self.db.get(Model, req.model_id)
        if model is None:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown model_id")
        sub = self.db.get(ClientSubscription, (req.client_id, req.model_id))
        multiplier = req.multiplier
        if sub is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No subscription to redeem from")
        # A fully-redeemed subscription is never deleted (multiplier floored
        # at 0, not dropped -- see _execute_redemption_approval), so `sub is
        # None` alone no longer catches "nothing left to redeem." Distinct
        # from that 404: the row exists, there's just nothing left on it.
        if sub.multiplier <= 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY,
                "No units remaining to redeem from this subscription",
            )
        if req.emergent:
            multiplier = sub.multiplier  # D-3: emergent redeems the FULL current holding
        # Same guard as submit_allotment: 0 is a no-op ticket, and a negative
        # value would ADD units on approval (agg_after = agg_before - multiplier).
        if multiplier <= 0:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Redemption units must be positive"
            )
        if multiplier > sub.multiplier:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_ENTITY, "Redemption exceeds current subscription"
            )

        amount = multiplier * (model.model_size or Decimal("0"))
        status_ = (
            AllotRdmpStatus.AWAITING_CO if self._needs_co(amount) else AllotRdmpStatus.AWAITING_PM
        )
        agg_before = self.repo.sum_subscription_multiplier(req.model_id)
        agg_after = agg_before - multiplier  # preview snapshot; not applied until final approval

        expected_cash_out = req.expected_cash_out
        if req.emergent:
            expected_cash_out = date.today() + timedelta(days=1)  # D-3: forced T+1

        try:
            allotment = self.repo.create_allotment(
                user_id=req.client_id,
                model_id=req.model_id,
                multiplier=multiplier,
                agg_before=agg_before,
                agg_after=agg_after,
                kind=AllotRdmpKind.REDEMPTION,
                status=status_,
                note="emergent redemption" if req.emergent else "redemption",
                expected_cash_out=(
                    datetime.combine(expected_cash_out, datetime.min.time())
                    if expected_cash_out
                    else None
                ),
                emergent=req.emergent,
            )
            self._link_ticket_if_requested(allotment, req.source_ticket_ref)
            self.repo.create_event(
                user_id=req.client_id,
                category="Account Notification",
                title="Redemption submitted",
                body=(
                    f"A redemption of {_units(multiplier)} unit(s) in {model.name} "
                    "was submitted for approval."
                ),
            )
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._allotment_to_dto(allotment)

    # ---- PM: redemption decide (BE-4) --------------------------------------
    def pm_decide_redemption(
        self, allotment_id: uuid.UUID, req: RedemptionDecisionReq, *, decided_by: str
    ) -> AllotRdmptDTO:
        row = self.repo.get_allotment(allotment_id)
        if row is None or row.kind != AllotRdmpKind.REDEMPTION:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown redemption")
        if row.status == AllotRdmpStatus.AWAITING_CO:
            raise HTTPException(status.HTTP_409_CONFLICT, "Awaiting Compliance decision first")
        if row.status != AllotRdmpStatus.AWAITING_PM:
            raise HTTPException(status.HTTP_409_CONFLICT, "Redemption already decided")

        try:
            if req.verdict == "reject":
                if not (req.reason or "").strip():
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "reason is required")
                ticket = self._linked_ticket(row.id)
                if ticket is not None and ticket.status == TicketStatus.DECLINED:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT, "This request was already declined by the RM"
                    )
                row.status = AllotRdmpStatus.REJECTED
                row.reject_reason = req.reason
                row.decided_by = decided_by
                row.decided_at = datetime.utcnow()
                if ticket is not None:
                    ticket.status = TicketStatus.DECLINED
                    ticket.response_note = req.reason
                    ticket.responded_by = decided_by
                    ticket.responded_at = datetime.utcnow()
                reject_model = self.db.get(Model, row.model_id)
                self.repo.create_event(
                    user_id=row.user_id,
                    category="Requests Status",
                    title="Redemption declined",
                    body=(
                        f"Your redemption of {_units(row.multiplier)} unit(s) in "
                        f"{reject_model.name if reject_model else 'your model'} was declined. "
                        f'Reason: "{req.reason}"'
                    ),
                )
            else:  # approve -- awaiting_pm is always the LAST gate (D-2's sequential
                # machine: awaiting_co -> awaiting_pm -> approved), so this is final.
                self._execute_redemption_approval(row, decided_by=decided_by)
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._allotment_to_dto(row)

    def _execute_redemption_approval(
        self, row: ClientAllotmentRedemption, *, decided_by: str
    ) -> None:
        """Terminal step, called only from pm_decide_redemption above (this same
        unit) once a row reaches its final PM gate. (1) read agg_before, (2)
        decrement client_subscriptions.multiplier (floored at 0 -- never
        deleted; there is no literal "unsubscription", the row is the
        client_ib_accounts binding's permanent anchor and a later
        re-subscription is always Add Allotment on this same row), (3)
        agg_after = agg_before - row.multiplier, (4) status=approved +
        decided_by/decided_at, (5) insert client_events. No commit here --
        caller's txn boundary. Defined in this unit (not BE-5) because
        pm_decide_redemption, its only caller, lives here."""
        self._guard_against_rm_decline(row.id)
        model = self.db.get(Model, row.model_id)
        assert model is not None
        agg_before = self.repo.sum_subscription_multiplier(row.model_id)

        sub = self.db.get(ClientSubscription, (row.user_id, row.model_id))
        assert sub is not None
        remaining = sub.multiplier - row.multiplier
        sub.multiplier = remaining if remaining > 0 else Decimal("0")

        agg_after = agg_before - row.multiplier

        row.status = AllotRdmpStatus.APPROVED
        row.decided_by = decided_by
        row.decided_at = datetime.utcnow()
        row.agg_before = agg_before  # re-snapshotted at the point of real effect
        row.agg_after = agg_after

        self.repo.create_event(
            user_id=row.user_id,
            category="Account Notification",
            title="Redemption approved",
            body=f"Your redemption of {_units(row.multiplier)} unit(s) in {model.name} has been approved.",
        )

    # ---- CO: redemption decide (BE-5) --------------------------------------
    def co_decide_redemption(
        self, allotment_id: uuid.UUID, req: RedemptionDecisionReq, *, decided_by: str
    ) -> AllotRdmptDTO:
        row = self.repo.get_allotment(allotment_id)
        if row is None or row.kind != AllotRdmpKind.REDEMPTION:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown redemption")
        if row.status != AllotRdmpStatus.AWAITING_CO:
            raise HTTPException(status.HTTP_409_CONFLICT, "Not awaiting Compliance decision")

        try:
            if req.verdict == "reject":
                if not (req.reason or "").strip():
                    raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "reason is required")
                ticket = self._linked_ticket(row.id)
                if ticket is not None and ticket.status == TicketStatus.DECLINED:
                    raise HTTPException(
                        status.HTTP_409_CONFLICT, "This request was already declined by the RM"
                    )
                row.status = AllotRdmpStatus.REJECTED
                row.reject_reason = req.reason
                row.decided_by = decided_by
                row.decided_at = datetime.utcnow()
                if ticket is not None:
                    ticket.status = TicketStatus.DECLINED
                    ticket.response_note = req.reason
                    ticket.responded_by = decided_by
                    ticket.responded_at = datetime.utcnow()
                reject_model = self.db.get(Model, row.model_id)
                self.repo.create_event(
                    user_id=row.user_id,
                    category="Requests Status",
                    title="Redemption declined",
                    body=(
                        f"Your redemption of {_units(row.multiplier)} unit(s) in "
                        f"{reject_model.name if reject_model else 'your model'} was declined. "
                        f'Reason: "{req.reason}"'
                    ),
                )
            else:  # approve -- D-2: CO is the FIRST gate for a >$300k row; hand off
                # to PM. Never transitions straight to approved -- PM still owes
                # the terminal decision (BE-4's _execute_redemption_approval),
                # so decided_by/decided_at/execute are NOT stamped here.
                row.status = AllotRdmpStatus.AWAITING_PM
            self.db.commit()
        except Exception:
            self.db.rollback()
            raise
        return self._allotment_to_dto(row)

    # ---- PM: allotments -----------------------------------------------------
    def list_allotments(self) -> list[AllotRdmptDTO]:
        return [self._allotment_to_dto(a) for a in self.repo.list_allotments()]

    def acknowledge_allotment(self, allotment_id: uuid.UUID, *, acked_by: str) -> AllotRdmptDTO:
        allotment = self.repo.get_allotment(allotment_id)
        if allotment is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown allotment")
        if allotment.status != "pending":
            raise HTTPException(status.HTTP_409_CONFLICT, "Allotment already acknowledged")
        self._guard_against_rm_decline(allotment.id)

        allotment.status = AllotRdmpStatus.ACKNOWLEDGED
        allotment.acknowledged_by = acked_by
        allotment.acknowledged_at = datetime.utcnow()
        self.db.commit()
        return self._allotment_to_dto(allotment)

    # ---- Client: subscriptions / events --------------------------------------
    def client_subscriptions(self, user_id: uuid.UUID) -> list[SubscriptionDTO]:
        return [
            SubscriptionDTO(
                model_id=model.id,
                model_name=model.name,
                units=float(sub.multiplier),
                client_ib=client_ib,
            )
            for sub, model, client_ib in self.repo.list_subscriptions_for_client(user_id)
        ]

    def client_events(self, user_id: uuid.UUID) -> list[ClientEventDTO]:
        return [
            ClientEventDTO(
                id=e.id, category=e.category, title=e.title, body=e.body, created_at=e.created_at
            )
            for e in self.repo.list_events_for_client(user_id)
        ]

    def _contact_log_to_dto(self, log: ClientContactLog) -> ContactLogEntryDTO:
        logged_by = self.repo._resolve_uid_to_display_name(log.logged_by_uid) or log.logged_by_uid
        return ContactLogEntryDTO(
            id=log.id,
            topic=log.topic,
            channel=log.channel,
            occurred_at=log.occurred_at,
            description=log.description,
            interest=log.interest,
            complaint=log.complaint,
            follow_up=log.follow_up,
            logged_by=logged_by,
            doc_filename=log.doc_filename,
            doc_size_bytes=log.doc_size_bytes,
            created_at=log.created_at,
        )

    def list_contact_logs(self, client_id: uuid.UUID) -> list[ContactLogEntryDTO]:
        return [self._contact_log_to_dto(log) for log in self.repo.list_contact_logs(client_id)]

    def download_contact_log_attachment(
        self, client_id: uuid.UUID, log_id: uuid.UUID
    ) -> tuple[BinaryIO, str, str | None]:
        log = self.repo.get_contact_log(client_id, log_id)
        if log is None or log.doc_storage_key is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "No file attached to this contact log")
        stream = get_storage(Bucket.CONTACT_LOG).open(log.doc_storage_key)
        return stream, log.doc_filename or "attachment", log.doc_content_type

    def create_contact_log(
        self,
        client_id: uuid.UUID,
        *,
        caller_uid: str,
        topic: str,
        channel: str,
        occurred_at: datetime,
        description: str,
        interest: str | None,
        complaint: str | None,
        follow_up: str | None,
        file: UploadFile | None,
    ) -> ContactLogEntryDTO:
        doc_storage_key = doc_filename = doc_content_type = None
        doc_size_bytes = None
        if file is not None:
            doc_filename = fix_mojibake_filename(file.filename)
            doc_content_type, doc_size_bytes = validate_upload(
                doc_filename or "upload",
                file.file,
                types=_CONTACT_LOG_CONTENT_TYPES,
                max_bytes=CONTACT_LOG_MAX_UPLOAD_BYTES,
            )
            doc_storage_key = get_storage(Bucket.CONTACT_LOG).save(
                file.file,
                suggested_name=doc_filename or "upload",
                content_type=doc_content_type,
                subdir=self._client_folder(client_id, bucket=Bucket.CONTACT_LOG),
            )
        log = self.repo.create_contact_log(
            user_id=client_id,
            logged_by_uid=caller_uid,
            topic=topic,
            channel=channel,
            occurred_at=occurred_at,
            description=description,
            interest=interest,
            complaint=complaint,
            follow_up=follow_up,
            doc_storage_key=doc_storage_key,
            doc_filename=doc_filename,
            doc_content_type=doc_content_type,
            doc_size_bytes=doc_size_bytes,
        )
        self.db.commit()
        return self._contact_log_to_dto(log)

    # ---- RM: Model Subscription read endpoints (014 D / BE-9) ---------------
    def list_subscriptions(self, *, role: AdminRole, rm_uid: str) -> list[ClientSubscriptionsDTO]:
        """Groups the repo's flat joined rows by client, scoped to the caller's
        visible book. Reuses ClientRepository's own visibility rule instead of
        duplicating FULL_VISIBILITY_ROLES/assigned_rm_uid filtering as a second
        SQL WHERE clause -- local import to avoid a module-level onboarding<->clients
        circular dependency (both packages already reference each other's models,
        never each other's service/router, at import time)."""
        from app.libs.clients.repository import ClientRepository

        visible_ids = {row.id for row in ClientRepository(self.db).list_visible(role, rm_uid)}
        accounts_by_pair = client_ib_accounts.assigned_by_pair(self.db)
        by_client: dict[uuid.UUID, ClientSubscriptionsDTO] = {}
        for profile, sub, model in self.repo.list_all_subscriptions():
            if str(profile.user_id) not in visible_ids:
                continue
            amount = sub.multiplier * (model.model_size or Decimal("0"))
            row = ClientSubscriptionRowDTO(
                model_id=model.id,
                model_name=model.name,
                units=sub.multiplier,
                mgmt_fee=(
                    sub.mgmt_fee_override
                    if sub.mgmt_fee_override is not None
                    else (model.mgmt_fee or Decimal("0"))
                ),
                incentive_fee=(
                    sub.incentive_fee_override
                    if sub.incentive_fee_override is not None
                    else (model.incentive_fee or Decimal("0"))
                ),
                accounts=accounts_by_pair.get((profile.user_id, model.id), []),
                amount=amount,
            )
            bucket = by_client.setdefault(
                profile.user_id,
                ClientSubscriptionsDTO(
                    client_id=profile.user_id, client_name=profile.name or "", subscriptions=[]
                ),
            )
            bucket.subscriptions.append(row)
        return list(by_client.values())

    def client_allotments(self, client_id: uuid.UUID) -> list[AllotRdmptDTO]:
        return [self._allotment_to_dto(a) for a in self.repo.list_allotments_for_client(client_id)]

    # ---- internal helpers -----------------------------------------------
    def _require_onboarding(self, onboarding_id: uuid.UUID) -> ClientOnboarding:
        onboarding = self.repo.get_by_id(onboarding_id)
        if onboarding is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown onboarding cycle")
        return onboarding

    def _require_document(self, onboarding_id: uuid.UUID, doc_type: str) -> OnboardingDocument:
        doc = self.repo.get_document(onboarding_id, doc_type)
        if doc is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown document")
        return doc

    def _doc_to_dto(self, doc: OnboardingDocument) -> DocumentDTO:
        spec = get_doc_spec(doc.doc_type)
        onboarding = self.repo.get_by_id(doc.onboarding_id)
        uploaded_by = self.repo._resolve_uid_to_display_name_with_role(doc.uploaded_by)
        if uploaded_by is not None and onboarding is not None and doc.uploaded_by is not None:
            user = self.db.query(User).filter(User.firebase_uid == doc.uploaded_by).one_or_none()
            if user is not None and user.id == onboarding.user_id:
                # _resolve_uid_to_display_name_with_role only knows AdminProfile,
                # so a client uploader falls through its coalesce to Uploader.email
                # -- look up the client's own display name instead.
                profile = (
                    self.db.query(ClientProfile)
                    .filter(ClientProfile.user_id == user.id)
                    .one_or_none()
                )
                client_name = (profile.name if profile else None) or user.email or uploaded_by
                uploaded_by = f"{client_name} (client)"
        return DocumentDTO(
            doc_type=doc.doc_type,
            label=spec.label,
            status=doc.status.value,
            filename=doc.filename,
            required=spec.required,
            periodic_review=spec.periodic_review,
            reviewed_at=doc.reviewed_at,
            expires_at=doc.expires_at,
            can_reupload=doc.status in _CAN_REUPLOAD_STATUSES,
            uploaded_by=uploaded_by,
            uploaded_at=doc.uploaded_at,
            approved_at=doc.reviewed_at if doc.status == DocStatus.VERIFIED else None,
        )

    @staticmethod
    def _client_ref(user_id: uuid.UUID) -> str:
        """Widened 2026-07-20 (C-7): display convention only, never stored --
        derived from a UUID already unique per user, so two clients never
        collide."""
        return f"MEGA-{str(user_id).split('-')[0][:4].upper()}"

    def _to_dto(
        self, onboarding: ClientOnboarding, *, with_documents: bool = False
    ) -> OnboardingDTO:
        display = self.repo.display_fields(onboarding)
        verified, required = self.repo.counts(onboarding.id)
        # mgmt_fee/incentive_fee are always populated by create_cycle -- nullable only
        # because client_subscriptions rows (which share this column definition) may
        # legitimately have neither set.
        mgmt_fee = onboarding.mgmt_fee
        incentive_fee = onboarding.incentive_fee
        assert mgmt_fee is not None and incentive_fee is not None
        return OnboardingDTO(
            id=onboarding.id,
            user_id=onboarding.user_id,
            client_name=display.client_name,
            email=display.email,
            assigned_rm=display.assigned_rm,
            asst_rm=display.asst_rm,
            client_ref=self._client_ref(onboarding.user_id),
            primary_phone=display.primary_phone,
            address=display.address,
            country_of_residence=display.country_of_residence,
            id_type=onboarding.id_type,
            id_number=onboarding.id_number,
            client_ib=display.client_ib or "",
            accounts=[
                BookAccount(book=row["book"], account=row["account"])
                for row in client_ib_accounts.assigned_for(
                    self.db, user_id=onboarding.user_id, model_id=onboarding.model_id
                )
            ],
            sw_account=onboarding.sw_account or "",
            status=onboarding.status.value,
            kind=onboarding.kind.value,
            model_id=onboarding.model_id,
            model_name=display.model_name,
            units=float(onboarding.multiplier),
            mgmt_fee=float(mgmt_fee),
            incentive_fee=float(incentive_fee),
            verified_count=verified,
            required_count=required,
            compl_note=onboarding.compl_note,
            submitted_at=onboarding.submitted_at,
            decided_at=onboarding.decided_at,
            created_at=onboarding.created_at,
            approved_by=display.approved_by,
            documents=[self._doc_to_dto(d) for d in self.repo.documents_for(onboarding.id)]
            if with_documents
            else [],
        )

    def _allotment_to_dto(self, allotment: ClientAllotmentRedemption) -> AllotRdmptDTO:
        model = self.db.get(Model, allotment.model_id)
        assert model is not None
        amount = allotment.multiplier * (model.model_size or Decimal("0"))
        source_onboarding = self.repo.get_by_user_id(allotment.user_id)
        assigned_rm = (
            self.repo.display_fields(source_onboarding).assigned_rm if source_onboarding else ""
        )
        accounts = client_ib_accounts.assigned_for(
            self.db, user_id=allotment.user_id, model_id=allotment.model_id
        )
        return AllotRdmptDTO(
            id=allotment.id,
            reference=allotment.reference,
            model_id=model.id,
            model_name=model.name,
            units=float(allotment.multiplier),
            amount=float(amount),
            kind=allotment.kind.value,
            status=allotment.status.value,
            note=allotment.note,
            agg_before=float(allotment.agg_before),
            agg_after=float(allotment.agg_after),
            expected_cash_in=allotment.expected_cash_in,
            rm=assigned_rm,
            created_at=allotment.created_at,
            acknowledged_at=allotment.acknowledged_at,
            emergent=allotment.emergent,
            expected_cash_out=allotment.expected_cash_out,
            decided_by=allotment.decided_by,
            decided_at=allotment.decided_at,
            reject_reason=allotment.reject_reason,
            has_transaction_detail=self.repo.get_transaction_detail(allotment.id) is not None,
            accounts=accounts,
        )

    def _transaction_detail_to_dto(self, detail: TransactionDetail) -> TransactionDetailDTO:
        return TransactionDetailDTO(
            id=detail.id,
            allotment_id=detail.allotment_id,
            bank_account=detail.bank_account,
            settlement_amount=float(detail.settlement_amount),
            transaction_date=detail.transaction_date,
            transaction_time=detail.transaction_time,
            currency=detail.currency,
            reference_no=detail.reference_no,
            filed_by=detail.filed_by,
            filed_at=detail.filed_at,
        )
