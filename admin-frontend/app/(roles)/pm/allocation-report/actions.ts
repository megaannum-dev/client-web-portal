"use server";

import { apiClient, type APIResult } from "@/server/api-client";
import { ENDPOINTS } from "@/server/endpoints";
import type {
  ApproveResult,
  ReportDraft,
  ReportHistory,
  SnapshotView,
} from "@/lib/pm/allocationReport";

const BASE = ENDPOINTS.PM.ALLOCATION_REPORT;

function failed(error: unknown): { success: false; error: string; code: string } {
  return {
    success: false,
    error: error instanceof Error ? error.message : String(error),
    code: "ACTION_ERROR",
  };
}

export async function getDraft(tradeDate?: string): Promise<APIResult<ReportDraft>> {
  try {
    return await apiClient<ReportDraft>(
      tradeDate ? `${BASE}/draft?trade_date=${encodeURIComponent(tradeDate)}` : `${BASE}/draft`,
    );
  } catch (e) {
    return failed(e);
  }
}

export async function getHistory(sourceDay: string): Promise<APIResult<ReportHistory>> {
  try {
    return await apiClient<ReportHistory>(
      `${BASE}/history?source_day=${encodeURIComponent(sourceDay)}`,
    );
  } catch (e) {
    return failed(e);
  }
}

export async function approveReport(draft: SnapshotView): Promise<APIResult<ApproveResult>> {
  try {
    return await apiClient<ApproveResult>(`${BASE}/approve`, {
      method: "POST",
      body: JSON.stringify({ draft }),
    });
  } catch (e) {
    return failed(e);
  }
}
