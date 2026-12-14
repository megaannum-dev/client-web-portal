"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  approveReport,
  getDraft,
  getHistory,
} from "@/app/(roles)/pm/allocation-report/actions";
import type {
  ReportDraft,
  ReportHistory,
  SnapshotView,
} from "@/lib/pm/allocationReport";

export interface ApproveOutcome {
  success: boolean;
  error?: string;
  code?: string;
}

export interface InitialAllocationDraft {
  draft: ReportDraft | null;
  error: string | null;
}

function cloneSnapshotJson(s: SnapshotView | null | undefined): SnapshotView | null {
  return s ? (JSON.parse(JSON.stringify(s)) as SnapshotView) : null;
}

export function useAllocationReport(initial?: InitialAllocationDraft) {
  const hasInitial = initial !== undefined;

  const [draft, setDraft] = useState<ReportDraft | null>(() =>
    hasInitial ? initial.draft : null,
  );
  const [cachedDraft, setCachedDraft] = useState<SnapshotView | null>(() =>
    hasInitial ? cloneSnapshotJson(initial.draft?.draft) : null,
  );
  const [history, setHistory] = useState<ReportHistory | null>(null);
  const [pickedDay, setPickedDay] = useState<string | null>(null);
  const [loading, setLoading] = useState<boolean>(() => !hasInitial);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [error, setError] = useState<string | null>(() =>
    hasInitial ? initial.error : null,
  );
  const [historyError, setHistoryError] = useState<string | null>(null);

  const prevInitialRef = useRef<{
    hasInitial: boolean;
    draft: ReportDraft | null;
    error: string | null;
  }>({
    hasInitial,
    draft: hasInitial ? initial.draft : null,
    error: hasInitial ? initial.error : null,
  });

  useEffect(() => {
    if (!hasInitial) return;
    const nextDraft = initial.draft;
    const nextError = initial.error;
    const prev = prevInitialRef.current;
    if (
      prev.hasInitial !== hasInitial ||
      prev.draft !== nextDraft ||
      prev.error !== nextError
    ) {
      prevInitialRef.current = {
        hasInitial,
        draft: nextDraft,
        error: nextError,
      };
      setDraft(nextDraft);
      setError(nextError);
      setCachedDraft(cloneSnapshotJson(nextDraft?.draft));
      setLoading(false);
    }
  }, [hasInitial, initial?.draft, initial?.error]);

  const loadDraft = useCallback(async () => {
    setLoading(true);
    const d = await getDraft();
    if (d.success) {
      setDraft(d.data);
      setCachedDraft(cloneSnapshotJson(d.data.draft));
      setError(null);
    } else {
      setError(d.error);
    }
    setLoading(false);
  }, []);

  const didAutoFetchRef = useRef(false);
  useEffect(() => {
    if (hasInitial || didAutoFetchRef.current) return;
    didAutoFetchRef.current = true;
    void loadDraft();
  }, [hasInitial, loadDraft]);

  useEffect(() => {
    if (!pickedDay) {
      setHistory(null);
      setHistoryError(null);
      setHistoryLoading(false);
      return;
    }
    let cancelled = false;
    setHistoryLoading(true);
    setHistoryError(null);
    void getHistory(pickedDay).then((r) => {
      if (cancelled) return;
      if (r.success) {
        setHistory(r.data);
        setHistoryError(null);
      } else {
        setHistory(null);
        setHistoryError(r.error);
      }
      setHistoryLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, [pickedDay]);

  const reload = useCallback(async () => {
    await loadDraft();
    if (pickedDay) {
      setHistoryLoading(true);
      const r = await getHistory(pickedDay);
      if (r.success) {
        setHistory(r.data);
        setHistoryError(null);
      } else {
        setHistoryError(r.error);
      }
      setHistoryLoading(false);
    }
  }, [loadDraft, pickedDay]);

  const approve = useCallback(async (): Promise<ApproveOutcome> => {
    if (!cachedDraft) {
      return { success: false, error: "No draft to approve." };
    }
    const r = await approveReport(cachedDraft);
    if (r.success) {
      await loadDraft();
      return { success: true };
    }
    return { success: false, error: r.error, code: r.code };
  }, [cachedDraft, loadDraft]);

  return {
    draft,
    cachedDraft,
    history,
    pickedDay,
    setPickedDay,
    loading,
    historyLoading,
    error,
    historyError,
    reload,
    approve,
  };
}
