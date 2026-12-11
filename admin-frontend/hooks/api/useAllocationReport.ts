"use client";

import { useCallback, useEffect, useState } from "react";
import { approveReport, getDraft, getHistory } from "@/app/(roles)/pm/allocation-report/actions";
import type { ReportDraft, ReportHistory } from "@/lib/pm/allocationReport";

export interface ApproveOutcome {
  success: boolean;
  error?: string;
  code?: string;
}

export function useAllocationReport() {
  const [draft, setDraft] = useState<ReportDraft | null>(null);
  const [history, setHistory] = useState<ReportHistory | null>(null);
  const [pickedDay, setPickedDay] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [historyError, setHistoryError] = useState<string | null>(null);

  const loadDraft = useCallback(async () => {
    setLoading(true);
    const d = await getDraft();
    if (d.success) {
      setDraft(d.data);
      setError(null);
    } else {
      setError(d.error);
    }
    setLoading(false);
  }, []);

  useEffect(() => {
    void loadDraft();
  }, [loadDraft]);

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
    if (!draft?.tradeDate || !draft.draftDigest) {
      return { success: false, error: "No draft to approve." };
    }
    const r = await approveReport(draft.tradeDate, draft.draftDigest);
    if (r.success) await loadDraft();
    return r.success ? { success: true } : { success: false, error: r.error, code: r.code };
  }, [draft, loadDraft]);

  return {
    draft,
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
