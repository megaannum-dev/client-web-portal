import fs from "node:fs";
import path from "node:path";
import type { DraftSchemaWarning } from "./allocationReport";
import { validateAllocationDraftCore } from "./allocationValidationCore";
import bundledSchema from "./allocation_report_v1.0.schema.json";

export type { DraftSchemaWarning };

export function loadAllocationSchema(): Record<string, unknown> {
  const backendSchemaPath = path.resolve(
    process.cwd(),
    "../api-backend/app/core/schemas/allocation_report_v1.0.schema.json"
  );
  if (fs.existsSync(backendSchemaPath)) {
    return JSON.parse(
      fs.readFileSync(backendSchemaPath, "utf8")
    ) as Record<string, unknown>;
  }
  return bundledSchema as Record<string, unknown>;
}

export function validateAllocationDraft(
  draft: Record<string, unknown>,
  schema: Record<string, unknown> = loadAllocationSchema()
): DraftSchemaWarning[] {
  return validateAllocationDraftCore(draft, schema);
}
