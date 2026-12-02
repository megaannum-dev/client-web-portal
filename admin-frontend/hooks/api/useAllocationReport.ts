"use client";

import { useCallback, useEffect, useState } from "react";
import { approveReport, getDraft, getSnapshots } from "@/app/(roles)/pm/allocation-report/actions";
import type { ReportDraft, ReportSnapshot } from "@/lib/pm/allocationReport";

export interface ApproveOutcome { success: boolean; error?: string; code?: string }

export function useAllocationReport() {
  const [draft, setDraft] = useState<ReportDraft | null>(null);
  const [snapshots, setSnapshots] = useState<ReportSnapshot[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    const [d, s] = await Promise.all([getDraft(), getSnapshots()]);
    if (d.success) { setDraft(d.data); setError(null); } else setError(d.error);
    if (s.success) setSnapshots(s.data);
    setLoading(false);
  }, []);

  useEffect(() => { void load(); }, [load]);

  const approve = useCallback(async (): Promise<ApproveOutcome> => {
    if (!draft?.tradeDate || !draft.draftDigest) return { success: false, error: "No draft to approve." };
    const r = await approveReport(draft.tradeDate, draft.draftDigest);
    if (r.success) await load();
    return r.success ? { success: true } : { success: false, error: r.error, code: r.code };
  }, [draft, load]);

  return { draft, snapshots, loading, error, reload: load, approve };
}
