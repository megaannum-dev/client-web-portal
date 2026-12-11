// Hand-written wire types for /api/pm/allocation-report (no codegen). The envelope is camelCase;
// `content` is the contract body in its own snake_case.
export interface ReportIssue {
  code: string;
  path: string;
  message: string;
}

export interface ReportAccount {
  ib_account: string;
  client_ref: string;
  model_code: string;
  capital_usd: number;
  account_value_usd: number;
  status: string;
  effective_from: string;
  permissions: string[];
  mandate_ok: boolean;
  change: string;
  cash_date?: string;
}

export interface ReportModel {
  model_code: string;
  capital_total_usd: number;
  account_count: number;
}

export interface ReportContent {
  fa_master: string;
  models: ReportModel[];
  accounts: ReportAccount[];
}

export interface PcStatus {
  status: "accepted" | "accepted_with_warnings" | "rejected" | string;
  errors: string[];
  warnings: string[];
  checkedAt: string;
}

export interface SnapshotView {
  sequence: number;
  reportId: string;
  tradeDate: string;
  sourceDay: string;
  createdAt: string;
  approvedBy: string;
  content: ReportContent;
  pc: PcStatus | null;
}

export interface ReportDraft {
  tradeDate: string | null;
  sourceDay: string | null;
  nonTradingDay: string | null;
  activityMissing: boolean;
  deadlineHkt: string;
  content: ReportContent | null;
  draftDigest: string | null;
  errors: ReportIssue[];
  warnings: ReportIssue[];
  activityDays: string[];
  usHolidays: string[];
  latestSnapshot: SnapshotView | null;
}

export interface ReportHistory {
  sourceDay: string;
  tradeDate: string | null;
  activityDays: string[];
  snapshot: SnapshotView | null;
}

export interface ApproveResult {
  sequence: number;
  reportId: string;
  tradeDate: string;
}
