"use server";

import { getAccountAllocations as _getAccountAllocations, getExecutions as _getExecutions, type APIResult } from "@/server/mobo";
import type { AccountAllocationsDTO } from "@/lib/mobo/allocations";
import type { UnifiedExecutionsViewDTO } from "@/lib/mobo/executions";
import { logger } from "@/lib/logger";

export async function getExecutionsView(day?: string): Promise<APIResult<UnifiedExecutionsViewDTO>> {
  try {
    logger.log("🔄 Fetching executions:", { day });
    const response = await _getExecutions(day);
    logger.json("✅ Get executions response:", response);
    return response;
  } catch (error) {
    console.error("❌ Error fetching executions:", { error, day });
    return {
      success: false,
      error: error instanceof Error ? error.message : String(error),
      code: "ACTION_ERROR",
    };
  }
}

export async function getAccountAllocationsView(day: string): Promise<APIResult<AccountAllocationsDTO>> {
  try {
    return await _getAccountAllocations(day);
  } catch (error) {
    return {
      success: false,
      error: error instanceof Error ? error.message : String(error),
      code: "ACTION_ERROR",
    };
  }
}
