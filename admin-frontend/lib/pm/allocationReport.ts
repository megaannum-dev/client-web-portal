// Hand-written wire types for /api/pm/allocation-report (no codegen). The envelope is camelCase;
// `content` is the contract body in its own snake_case.
export interface ReportIssue { code: string; path: string; message: string }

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

export interface ReportModel { model_code: string; capital_total_usd: number; account_count: number }

export interface ReportContent { fa_master: string; models: ReportModel[]; accounts: ReportAccount[] }

export interface ReportDraft {
  tradeDate: string | null;
  sourceDay: string | null;
  activityMissing: boolean;
  deadlineHkt: string;
  content: ReportContent | null;
  draftDigest: string | null;
  errors: ReportIssue[];
  warnings: ReportIssue[];
}

export interface PcStatus {
  status: "accepted" | "accepted_with_warnings" | "rejected" | string;
  errors: unknown;
  warnings: unknown;
  checkedAt: string;
}

export interface ReportSnapshot {
  sequence: number;
  reportId: string;
  tradeDate: string;
  createdAt: string;
  approvedBy: string;
  modelCount: number;
  accountCount: number;
  pc: PcStatus | null;
}

export interface ApproveResult { sequence: number; reportId: string; tradeDate: string }
