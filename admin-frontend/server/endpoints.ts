const PM = "/api/pm";
const RM = "/api/rm";
const MOBO = "/api/mobo";
const COMPLIANCE = "/api/compliance";
const CO = "/api/co";
const REPORTS = "/api/reports";
const ADMIN = "/api/admin";

export const ENDPOINTS = {
  PM: {
    MODELS:              `${PM}/models`,
    IB_ACCOUNT_REGISTRY: `${PM}/ib-account-registry`,
    MODEL:               (id: string) => `${PM}/models/${id}`,
    MATERIALS:           (id: string) => `${PM}/models/${id}/materials`,
    SYMBOLS:             (id: string) => `${PM}/models/${id}/symbols`,
    SYMBOL:              (id: string, sym: string) => `${PM}/models/${id}/symbols/${encodeURIComponent(sym)}`,
    DOWNLOAD:            (id: string, mid: string) => `${PM}/models/${id}/materials/${mid}/download`,
    CHANGES:             (id: string) => `${PM}/models/${id}/changes`,
    // PUBLISH removed — use MODEL(id) with PATCH {status:'live'} (D-1)
    // DELETE removed — use MODEL(id) with PATCH {status:'deleted'} (D-1)
    ALLOCATION:          `${PM}/allocation`,
    // PERIODS removed — periods are embedded in GET /allocation (D-2)
    // CONFIRM removed — use PATCH_PERIOD(id) with {status:'confirmed'} (D-3)
    PATCH_PERIOD:        (id: string) => `${PM}/allocation/periods/${id}`,
    ALLOCATION_REPORT: `${PM}/allocation-report`,
    ALLOTMENTS:      `${PM}/allotments`,
    ALLOTMENT_ACK:   (id: string) => `${PM}/allotments/${id}/acknowledge`,
    REDEMPTION_DECIDE: (id: string) => `${PM}/redemptions/${id}/decide`,
  },
  RM: {
    CLIENTS: `${RM}/clients`,
    CLIENT:  (id: string) => `${RM}/clients/${encodeURIComponent(id)}`,
    ONBOARDINGS:      `${RM}/onboardings`,
    ONBOARDING:       (id: string) => `${RM}/onboardings/${id}`,
    ONBOARDING_DOC:   (id: string, docType: string) => `${RM}/onboardings/${id}/documents/${encodeURIComponent(docType)}`,
    ONBOARDING_DOWNLOAD:    (id: string, docType: string) => `${RM}/onboardings/${id}/documents/${encodeURIComponent(docType)}/download`,
    ONBOARDING_DOWNLOAD_ALL:(id: string) => `${RM}/onboardings/${id}/documents/download-all`,
    ONBOARDING_SUBMIT:(id: string) => `${RM}/onboardings/${id}/submit`,
    ONBOARDING_RM_OPTIONS: `${RM}/onboardings/rm-options`,
    ONBOARDING_DOC_SPECS: `${RM}/onboardings/doc-specs`,
    ONBOARDING_BY_CLIENT: (clientId: string) => `${RM}/onboardings/by-client/${encodeURIComponent(clientId)}`,
    CLIENT_EVENTS:        (clientId: string) => `${RM}/clients/${encodeURIComponent(clientId)}/events`,
    CLIENT_CONTACT_LOGS:  (clientId: string) => `${RM}/clients/${encodeURIComponent(clientId)}/contact-logs`,
    CLIENT_CONTACT_LOG_DOWNLOAD: (clientId: string, logId: string) =>
      `${RM}/clients/${encodeURIComponent(clientId)}/contact-logs/${encodeURIComponent(logId)}/download`,
    SUBSCRIPTIONS:            `${RM}/subscriptions`,
    SUBSCRIPTION_ALLOTMENTS:  (clientId: string) => `${RM}/subscriptions/${encodeURIComponent(clientId)}/allotments`,
    FREE_ACCOUNTS: (modelId: string) => `${RM}/models/${encodeURIComponent(modelId)}/free-accounts`,
    SUBMIT_ALLOTMENT:  `${RM}/allotment`,
    SUBMIT_REDEMPTION: `${RM}/redemption`,
    TRANSACTION_DETAIL: (allotmentId: string) => `${RM}/allotments/${allotmentId}/transaction-detail`,
    TICKETS:        `${RM}/tickets`,
    TICKET:         (ref: string) => `${RM}/tickets/${encodeURIComponent(ref)}`,
    TICKET_STATUS:  (ref: string) => `${RM}/tickets/${encodeURIComponent(ref)}/status`,
  },
  MOBO: {
    EXECUTIONS:    `${MOBO}/executions`,
    ACCOUNT_ALLOCATIONS: `${MOBO}/account-allocations`,
    PTA:      `${MOBO}/post-trade-allocation`,
    PTA_RUNS: `${MOBO}/post-trade-allocation/runs`,
    PTA_HISTORY: `${MOBO}/post-trade-allocation/history`,
  },
  COMPLIANCE: {
    ONBOARDINGS:        `${COMPLIANCE}/onboardings`,
    ONBOARDING_DOWNLOAD:(id: string, docType: string) => `${COMPLIANCE}/onboardings/${id}/documents/${encodeURIComponent(docType)}/download`,
    ONBOARDING_VERDICTS:(id: string) => `${COMPLIANCE}/onboardings/${id}/documents/verdicts`,
    ONBOARDING_APPROVE: (id: string) => `${COMPLIANCE}/onboardings/${id}/approve`,
    ONBOARDING_REPROVISION: (id: string) => `${COMPLIANCE}/onboardings/${id}/request-reprovision`,
    ONBOARDING_RESUBMIT:    (id: string) => `${COMPLIANCE}/onboardings/${id}/request-resubmit`,
    // NOTE: the decide/read routes below live under /api/co, not /api/compliance
    // (the backend's frozen seam pins CO decide to /co/redemptions/{id}/decide —
    // see proposal 016 §F-2 "Path note"). Do not "fix" these back to COMPLIANCE.
    REDEMPTIONS:       `${CO}/redemptions`,
    REDEMPTION_DECIDE: (id: string) => `${CO}/redemptions/${id}/decide`,
  },
  REPORTS: {
    EOM_COMMENTS: `${REPORTS}/eom-comments`,
    EOM_COMMENT: (reportName: string) => `${REPORTS}/eom-comments/${encodeURIComponent(reportName)}`,
  },
  IC_NOTES: {
    LIST:     `/api/ic-notes`,
    DOWNLOAD: (id: string) => `/api/ic-notes/${id}/download`,
  },
  SOP: {
    LIST:     `/api/sop`,
    ONE:      (id: string) => `/api/sop/${id}`,
    VERSIONS: (id: string) => `/api/sop/${id}/versions`,
    VERSION:  (id: string, v: number) => `/api/sop/${id}/versions/${v}`,
    DOWNLOAD: (id: string, v: number) => `/api/sop/${id}/versions/${v}/download`,
  },
  ADMIN: {
    STAFF:               `${ADMIN}/staff`,
    STAFF_MEMBER:        (uid: string) => `${ADMIN}/staff/${encodeURIComponent(uid)}`,
    STAFF_SET_PW_LINK:   (uid: string) => `${ADMIN}/staff/${encodeURIComponent(uid)}/set-password-link`,
    ACCESS_MATRIX:       `${ADMIN}/access/matrix`,
    ACCESS_OVERRIDES:    `${ADMIN}/access/overrides`,
    ACCESS_OVERRIDE:     (id: string) => `${ADMIN}/access/overrides/${encodeURIComponent(id)}`,
    AUDIT:               `${ADMIN}/audit`,
  },
} as const;
