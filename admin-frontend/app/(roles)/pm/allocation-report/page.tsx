// MegaCRM — PM · Allocation Report (Async React Server Component).
// Prefetches the draft on the server, ensures soft JSON Schema v1.0 warnings are
// attached onto initialDraft, and passes initialDraft + initialError into AllocationReportClient.
import { AllocationReportClient } from "@/components/pm/allocation-report/AllocationReportClient";
import type { ReportDraft, SnapshotView } from "@/lib/pm/allocationReport";
import { validateAllocationDraft } from "@/lib/pm/validateAllocationDraft";
import { getDraft } from "./actions";

function ensureSchemaWarnings(snap: SnapshotView): SnapshotView {
  if (snap.schemaWarnings !== undefined) return snap;
  return {
    ...snap,
    schemaWarnings: validateAllocationDraft(
      snap as unknown as Record<string, unknown>,
    ),
  };
}

export default async function AllocationReportPage() {
  const res = await getDraft();
  const initialDraft: ReportDraft | null = res.success
    ? {
        ...res.data,
        draft: res.data.draft ? ensureSchemaWarnings(res.data.draft) : null,
        snapshots: res.data.snapshots.map(ensureSchemaWarnings),
      }
    : null;
  const initialError = res.success ? null : res.error;

  return (
    <AllocationReportClient
      initialDraft={initialDraft}
      initialError={initialError}
    />
  );
}
