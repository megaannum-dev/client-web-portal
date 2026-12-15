"use server";

import { apiClient, type APIResult } from "@/server/api-client";
import { ENDPOINTS } from "@/server/endpoints";
import type {
  ApproveResult,
  ReportDraft,
  ReportHistory,
  SnapshotView,
} from "@/lib/pm/allocationReport";
import { validateAllocationDraft } from "@/lib/pm/validateAllocationDraft";

const BASE = ENDPOINTS.PM.ALLOCATION_REPORT;

function failed(error: unknown): { success: false; error: string; code: string } {
  return {
    success: false,
    error: error instanceof Error ? error.message : String(error),
    code: "ACTION_ERROR",
  };
}

function attachSchemaWarnings(snap: SnapshotView): SnapshotView {
  return {
    ...snap,
    schemaWarnings: validateAllocationDraft(
      snap as unknown as Record<string, unknown>,
    ),
  };
}

function stripWireOnlyFields(draft: SnapshotView): SnapshotView {
  const cleanDraft = { ...draft };
  delete cleanDraft.pc;
  delete cleanDraft.approved_by_name;
  delete cleanDraft.schemaWarnings;
  return cleanDraft;
}

export async function getDraft(tradeDate?: string): Promise<APIResult<ReportDraft>> {
  try {
    const res = await apiClient<ReportDraft>(
      tradeDate ? `${BASE}/draft?trade_date=${encodeURIComponent(tradeDate)}` : `${BASE}/draft`,
    );
    if (!res.success) return res;
    return {
      ...res,
      data: {
        ...res.data,
        draft: res.data.draft ? attachSchemaWarnings(res.data.draft) : null,
        snapshots: res.data.snapshots.map(attachSchemaWarnings),
      },
    };
  } catch (e) {
    return failed(e);
  }
}

export async function getHistory(tradeDate: string): Promise<APIResult<ReportHistory>> {
  try {
    const res = await apiClient<ReportHistory>(
      `${BASE}/history?trade_date=${encodeURIComponent(tradeDate)}`,
    );
    if (!res.success) return res;
    return {
      ...res,
      data: {
        ...res.data,
        snapshots: res.data.snapshots.map(attachSchemaWarnings),
      },
    };
  } catch (e) {
    return failed(e);
  }
}

export async function approveReport(draft: SnapshotView): Promise<APIResult<ApproveResult>> {
  try {
    const cleanDraft = stripWireOnlyFields(draft);
    return await apiClient<ApproveResult>(`${BASE}/approve`, {
      method: "POST",
      body: JSON.stringify({ draft: cleanDraft }),
    });
  } catch (e) {
    return failed(e);
  }
}
