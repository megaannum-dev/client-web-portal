"use server";

import { apiClient, type APIResult } from "@/server/api-client";
import { ENDPOINTS } from "@/server/endpoints";
import type { PtaViewDTO, PtaRunsDTO, PtaHistoryDTO } from "@/lib/mobo/types";
import type { AccountAllocationsDTO } from "@/lib/mobo/allocations";
import type { UnifiedExecutionsViewDTO } from "@/lib/mobo/executions";

export type { APIResult };

/** GET the unified CRM/IB/PC executions view; omitted day = latest day present. */
export async function getExecutions(day?: string): Promise<APIResult<UnifiedExecutionsViewDTO>> {
  const path = day
    ? `${ENDPOINTS.MOBO.EXECUTIONS}?day=${encodeURIComponent(day)}`
    : ENDPOINTS.MOBO.EXECUTIONS;
  return apiClient<UnifiedExecutionsViewDTO>(path);
}

/** GET PC/IB allocation pairs for one trade date. */
export async function getAccountAllocations(day: string): Promise<APIResult<AccountAllocationsDTO>> {
  return apiClient<AccountAllocationsDTO>(
    `${ENDPOINTS.MOBO.ACCOUNT_ALLOCATIONS}?day=${encodeURIComponent(day)}`,
  );
}

/** GET the view for a trade date; omitted date = most recent run (§4.1). */
export async function getPostTradeAllocation(date?: string): Promise<APIResult<PtaViewDTO>> {
  const path = date ? `${ENDPOINTS.MOBO.PTA}?date=${encodeURIComponent(date)}` : ENDPOINTS.MOBO.PTA;
  return apiClient<PtaViewDTO>(path);
}

/** GET the run list feeding the DateControl dropdown. */
export async function getPostTradeAllocationRuns(): Promise<APIResult<PtaRunsDTO>> {
  return apiClient<PtaRunsDTO>(ENDPOINTS.MOBO.PTA_RUNS);
}

/** GET the PTA history series for a date range. */
export async function getPostTradeAllocationHistory(
  fromDate: string,
  toDate: string,
  modelId?: string,
): Promise<APIResult<PtaHistoryDTO>> {
  let path = `${ENDPOINTS.MOBO.PTA_HISTORY}?from_date=${encodeURIComponent(fromDate)}&to_date=${encodeURIComponent(toDate)}`;
  if (modelId) path += `&model_id=${encodeURIComponent(modelId)}`;
  return apiClient<PtaHistoryDTO>(path);
}
