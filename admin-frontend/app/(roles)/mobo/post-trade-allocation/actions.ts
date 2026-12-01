"use server";

import {
  getPostTradeAllocation as _getPostTradeAllocation,
  getPostTradeAllocationRuns as _getPostTradeAllocationRuns,
  getPostTradeAllocationHistory as _getPostTradeAllocationHistory,
  type APIResult,
} from "@/server/mobo";
import type { PtaViewDTO, PtaRunsDTO, PtaHistoryDTO } from "@/lib/mobo/types";
import { logger } from "@/lib/logger";

function toErrorResult(error: unknown): { success: false; error: string; code: string } {
  return {
    success: false,
    error: error instanceof Error ? error.message : String(error),
    code: "ACTION_ERROR",
  };
}

export async function getView(date?: string): Promise<APIResult<PtaViewDTO>> {
  try {
    logger.log("🔄 Fetching PTA view:", { date });
    const response = await _getPostTradeAllocation(date);
    logger.json("✅ Get PTA view response:", response);
    return response;
  } catch (error) {
    console.error("❌ Error fetching PTA view:", { error, date });
    return toErrorResult(error);
  }
}

export async function getRuns(): Promise<APIResult<PtaRunsDTO>> {
  try {
    logger.log("🔄 Fetching PTA runs...");
    const response = await _getPostTradeAllocationRuns();
    logger.json("✅ Get PTA runs response:", response);
    return response;
  } catch (error) {
    console.error("❌ Error fetching PTA runs:", { error });
    return toErrorResult(error);
  }
}

export async function getHistory(
  fromDate: string,
  toDate: string,
  modelId?: string,
): Promise<APIResult<PtaHistoryDTO>> {
  try {
    return await _getPostTradeAllocationHistory(fromDate, toDate, modelId);
  } catch (error) {
    console.error("❌ Error fetching PTA history:", { error, fromDate, toDate, modelId });
    return toErrorResult(error);
  }
}
