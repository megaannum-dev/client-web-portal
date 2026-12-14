// MegaCRM — PM · Allocation Report (Async React Server Component).
// Prefetches the draft on the server, runs soft JSON Schema v1.0 checks, and passes the
// draft + soft warnings slot into AllocationReportClient.
import { TriangleAlert } from "@/lib/icons";
import { AllocationReportClient } from "@/components/pm/allocation-report/AllocationReportClient";
import {
  validateAllocationDraft,
  type DraftSchemaWarning,
} from "@/lib/pm/validateAllocationDraft";
import { getDraft } from "./actions";

export default async function AllocationReportPage() {
  const res = await getDraft();
  const initialDraft = res.success ? res.data : null;
  const initialError = res.success ? null : res.error;

  const warnings: DraftSchemaWarning[] = initialDraft?.draft
    ? validateAllocationDraft(
        initialDraft.draft as unknown as Record<string, unknown>,
      )
    : [];

  const schemaWarningsSlot =
    warnings.length > 0 ? (
      <div
        className="rounded-md border px-4 py-3"
        style={{
          background: "#fff6e6",
          borderColor: "#ffe2b0",
          color: "#9a5b00",
        }}
      >
        <div className="flex items-center gap-2 text-[13.5px] font-bold">
          <TriangleAlert size={15} strokeWidth={2} /> Schema warnings (
          {warnings.length}) — approval remains enabled
        </div>
        <ul className="mt-1.5 list-disc pl-6 text-[12.5px] leading-[1.6]">
          {warnings.map((w, idx) => (
            <li key={`${w.path}-${idx}`}>
              <span className="font-mono">{w.path}</span> — {w.message}
            </li>
          ))}
        </ul>
      </div>
    ) : null;

  return (
    <AllocationReportClient
      initialDraft={initialDraft}
      initialError={initialError}
      warningCount={warnings.length}
      schemaWarningsSlot={schemaWarningsSlot}
    />
  );
}
