"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { getAccountAllocationsView } from "@/app/(roles)/mobo/trade-reconciliation/actions";
import type { AccountAllocationsDTO } from "@/lib/mobo/allocations";

export function useAccountAllocations(day?: string) {
  const [data, setData] = useState<AccountAllocationsDTO | null>(null);
  const [loading, setLoading] = useState(Boolean(day));
  const [error, setError] = useState<string | null>(null);
  const inFlight = useRef(false);

  const doFetch = useCallback(async (d: string) => {
    if (inFlight.current) return;
    inFlight.current = true;
    setLoading(true);
    setError(null);
    try {
      const result = await getAccountAllocationsView(d);
      if (result.success) setData(result.data);
      else setError(result.error);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load allocations");
    } finally {
      setLoading(false);
      inFlight.current = false;
    }
  }, []);

  useEffect(() => {
    if (!day) {
      setData(null);
      setLoading(false);
      return;
    }
    doFetch(day);
  }, [day, doFetch]);

  return { data, loading, error };
}
