// Hand-written wire types for /api/pm/allocation-report (no codegen).
// Envelope fields are camelCase; SnapshotView is the allocation_report v1.0 contract body in snake_case.
export interface ReportModel {
  model_code: string;
  capital_total_usd: number;
  account_count: number;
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
  note?: string;
  cash_date?: string;
}

export interface SnapshotIntegrity {
  body_sha256: string;
  key_id: string;
  signature: string;
}

export interface DraftSchemaWarning {
  path: string;
  message: string;
  refLabel?: string;
  accountIndex?: number;
  field?: string;
}

export interface PcStatus {
  status: "accepted" | "accepted_with_warnings" | "rejected" | string;
  errors: string[];
  warnings: string[];
  checkedAt: string;
}

export interface SnapshotView {
  schema_version: string;
  report_type: string;
  report_id?: string;
  sequence: number;
  trade_date: string;
  as_of?: string;
  fa_master: string;
  prepared_by: string;
  approved_by?: string;
  approved_by_name?: string | null;
  models: ReportModel[];
  accounts: ReportAccount[];
  integrity?: SnapshotIntegrity;
  pc?: PcStatus | null;
  schemaWarnings?: DraftSchemaWarning[];
}

export interface ReportDraft {
  draft: SnapshotView | null;
  snapshots: SnapshotView[];
  activityMissing: boolean;
  nonTradingDay: string | null;
  draftOpenHkt?: string;
  deadlineHkt: string;
  sourceDay?: string | null;
  activityDays: string[];
  snapshotTradeDates?: string[];
  usHolidays: string[];
}

export interface ReportHistory {
  sourceDay: string | null;
  tradeDate: string | null;
  snapshots: SnapshotView[];
}

export interface ApproveResult {
  sequence: number;
  reportId: string;
  tradeDate: string;
}
