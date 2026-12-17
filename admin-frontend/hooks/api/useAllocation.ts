"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getAllocation, confirmPeriod as confirmPeriodAction } from "@/app/(roles)/pm/allocation-matrix/actions";
import { mapDtoToAllocationView, type AllocationView } from "@/lib/pm/allocation";
import type { DraftDistributions } from "@/lib/pm/types";

export interface UseAllocationResult {
  data: AllocationView | null;
  loading: boolean;
  error: string | null;
  refetch: () => void;
  confirmPeriod: (
    periodId: string,
    distributions?: DraftDistributions,
  ) => Promise<{ success: boolean; error?: string }>;
}

interface CacheEntry {
  view: AllocationView;
  etag: string;
}

// Module-scoped cache shared across hook instances for the same session.
const cache = new Map<string, CacheEntry>();

function cacheKey(period: string | undefined): string {
  return period ?? "__open__";
}

export function useAllocation(period?: string): UseAllocationResult {
  const [data, setData] = useState<AllocationView | null>(() => {
    const hit = cache.get(cacheKey(period));
    return hit?.view ?? null;
  });
  const [loading, setLoading] = useState(!cache.has(cacheKey(period)));
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);
  const periodRef = useRef(period);

  const doFetch = useCallback(async (p: string | undefined) => {
    if (inFlight.current) return;
    inFlight.current = true;

    const key = cacheKey(p);
    const cached = cache.get(key);

    // Confirmed (non-open) periods: once cached their ETag never changes.
    // Skip the network round-trip entirely.
    if (cached) {
      const targetLabel = p ?? (cached.view.openPeriod || cached.view.periods[0]?.label);
      const periodStatus = cached.view.periods.find(
        (per) => per.label === targetLabel,
      )?.status;
      if (periodStatus === "confirmed") {
        setData(cached.view);
        setLoading(false);
        inFlight.current = false;
        return;
      }
    }

    setLoading(true);
    setError(null);

    try {
      const { result, etag, notModified } = await getAllocation(p, cached?.etag);

      if (notModified && cached) {
        // 304: nothing changed — keep cached view, no re-render churn.
        setData(cached.view);
      } else if (result.success) {
        const view = mapDtoToAllocationView(result.data);
        cache.set(key, { view, etag: etag ?? "" });
        setData(view);
      } else if (result.code !== "NOT_MODIFIED") {
        setError(result.error);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load allocation");
    } finally {
      setLoading(false);
      inFlight.current = false;
    }
  }, []);

  // Refetch on mount and when period changes.
  useEffect(() => {
    periodRef.current = period;
    doFetch(period);
  }, [period, doFetch]);

  // Refetch on window refocus (stale-while-revalidate via ETag).
  useEffect(() => {
    const onFocus = () => {
      if (!document.hidden) doFetch(periodRef.current);
    };
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onFocus);
    return () => {
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onFocus);
    };
  }, [doFetch]);

  // Confirm the given period, invalidate stale open/label cache entries, and
  // reload the confirmed snapshot so the view immediately reflects frozen data.
  const doConfirm = useCallback(
    async (periodId: string, distributions?: DraftDistributions) => {
      try {
        const result = await confirmPeriodAction(periodId, distributions);
        if (result.success) {
          const confirmedLabel = result.data.label;
          cache.delete("__open__");
          cache.delete(cacheKey(periodRef.current));
          if (confirmedLabel) cache.delete(cacheKey(confirmedLabel));
          await doFetch(confirmedLabel || periodRef.current);
        }
        return { success: result.success, error: result.success ? undefined : result.error };
      } catch (err) {
        return { success: false, error: err instanceof Error ? err.message : "Confirm failed" };
      }
    },
    [doFetch],
  );

  return { data, loading, error, refetch: () => doFetch(period), confirmPeriod: doConfirm };
}
