"use server";

import { apiClient, type APIResult } from "@/server/api-client";
import { ENDPOINTS } from "@/server/endpoints";
import type { ApproveResult, ReportDraft, ReportSnapshot } from "@/lib/pm/allocationReport";

const BASE = ENDPOINTS.PM.ALLOCATION_REPORT;

function failed(error: unknown): { success: false; error: string; code: string } {
  return { success: false, error: error instanceof Error ? error.message : String(error), code: "ACTION_ERROR" };
}

export async function getDraft(tradeDate?: string): Promise<APIResult<ReportDraft>> {
  try {
    return await apiClient<ReportDraft>(
      tradeDate ? `${BASE}/draft?trade_date=${encodeURIComponent(tradeDate)}` : `${BASE}/draft`,
    );
  } catch (e) { return failed(e); }
}

export async function getSnapshots(): Promise<APIResult<ReportSnapshot[]>> {
  try {
    const r = await apiClient<{ snapshots: ReportSnapshot[] }>(`${BASE}/snapshots`);
    return r.success ? { success: true, data: r.data.snapshots } : r;
  } catch (e) { return failed(e); }
}

export async function approveReport(tradeDate: string, draftDigest: string): Promise<APIResult<ApproveResult>> {
  try {
    return await apiClient<ApproveResult>(`${BASE}/approve`, {
      method: "POST",
      body: JSON.stringify({ tradeDate, draftDigest }),
    });
  } catch (e) { return failed(e); }
}
