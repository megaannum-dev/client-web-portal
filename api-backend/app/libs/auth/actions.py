import enum


class Action(str, enum.Enum):
    USER_VIEW = "admin:user_view"
    USER_WRITE = "admin:user_write"
    CLIENT_VIEW = "clients:view"  # pre-kept for 004 (RM client onboarding)
    CLIENT_WRITE = "clients:write"  # pre-kept for 004 (RM client onboarding)
    # PM workspace — feature 006 (BE-2)
    MODEL_VIEW = "pm:model_view"
    MODEL_WRITE = "pm:model_write"
    ALLOCATION_VIEW = "pm:allocation_view"
    ALLOCATION_WRITE = "pm:allocation_write"
    # Allocation report (CRM -> PC contract v1.2)
    ALLOCATION_REPORT_VIEW = "pm:allocation_report_view"
    ALLOCATION_REPORT_APPROVE = "pm:allocation_report_approve"
    # Post-Trade Allocation — feature 011 (BE-4)
    POST_TRADE_ALLOCATION_VIEW = "mobo:pta_view"
    # Trade Reconciliation — feature 012 (BE-1)
    RECON_VIEW = "mobo:recon_view"
    # EoD Exception Report — feature 015 (BE-6)
    EOD_SIGNOFF = "mobo:eod_signoff"
    # Client Onboarding — feature 013 (BE-4)
    ONBOARDING_VIEW = "onboarding:view"  # RM: read-only board access for VIEW-level grants
    ONBOARDING_WRITE = "onboarding:write"  # RM: start / upload / submit
    SUBSCRIPTION_WRITE = "rm:subscription_write"  # RM: submit allotment / redemption, file transaction detail
    COMPLIANCE_VIEW = "compliance:view"  # COMPLIANCE: read the review queue + download KYC
    # COMPLIANCE: per-document verdict (valid / issue), approve, request resubmit
    # (reject), request reprovision, redemption decide
    COMPLIANCE_WRITE = "compliance:write"
    ALLOTMENT_ACKNOWLEDGE = "allotment:acknowledge"  # PM: acknowledge/decide allotments (write)
    ALLOTMENT_VIEW = "pm:allotment_view"  # BE-22 (C-12) — read-only sibling, see above
    EOM_COMMENT_WRITE = "reports:eom_comment_write"  # PM: write EoM report comments
    # IC Notes — module ic-notes (BE-2)
    IC_NOTES_VIEW = "ic_notes:view"
    IC_NOTES_WRITE = "ic_notes:write"
    # SOP library — module sop
    SOP_VIEW = "sop:view"
    SOP_WRITE = "sop:write"
