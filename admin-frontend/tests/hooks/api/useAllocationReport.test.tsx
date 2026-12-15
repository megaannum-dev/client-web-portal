import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/app/(roles)/pm/allocation-report/actions", () => ({
  getDraft: vi.fn(),
  getHistory: vi.fn(),
  approveReport: vi.fn(),
}));

import {
  approveReport,
  getDraft,
  getHistory,
} from "@/app/(roles)/pm/allocation-report/actions";
import { useAllocationReport } from "@/hooks/api/useAllocationReport";
import type {
  ReportDraft,
  ReportHistory,
  SnapshotView,
} from "@/lib/pm/allocationReport";

const UNSIGNED_DRAFT_SNAPSHOT: SnapshotView = {
  schema_version: "1.0",
  report_type: "allocation_report",
  sequence: 7,
  trade_date: "2026-12-11",
  fa_master: "F9999999",
  prepared_by: "crm-system",
  models: [
    { model_code: "DIV", capital_total_usd: 1_000_000, account_count: 1 },
  ],
  accounts: [
    {
      ib_account: "U1000001",
      client_ref: "C-1ABCDEF",
      model_code: "DIV",
      capital_usd: 1_000_000,
      account_value_usd: 1_010_000,
      status: "active",
      effective_from: "2026-12-11",
      permissions: ["stocks"],
      mandate_ok: true,
      change: "none",
    },
  ],
};

const SIGNED_SNAPSHOT: SnapshotView = {
  ...UNSIGNED_DRAFT_SNAPSHOT,
  report_id: "00000000-0000-0000-0000-000000000007",
  as_of: "2026-12-11T09:15:00+08:00",
  approved_by: "11111111-1111-1111-1111-111111111111",
  approved_by_name: "Alice PM",
  integrity: {
    body_sha256: "a".repeat(64),
    key_id: "crm-prod-1",
    signature: "sig-base64",
  },
  pc: null,
  schemaWarnings: [],
};

const SAMPLE_DRAFT: ReportDraft = {
  draft: { ...UNSIGNED_DRAFT_SNAPSHOT, schemaWarnings: [] },
  snapshots: [],
  activityMissing: false,
  nonTradingDay: null,
  draftOpenHkt: "17:00",
  deadlineHkt: "18:00",
  sourceDay: "2026-12-10",
  activityDays: ["2026-12-10", "2026-12-09"],
  snapshotTradeDates: ["2026-12-10"],
  usHolidays: ["2026-12-25"],
};

const SAMPLE_HISTORY: ReportHistory = {
  sourceDay: "2026-12-09",
  tradeDate: "2026-12-10",
  snapshots: [
    {
      ...SIGNED_SNAPSHOT,
      sequence: 6,
      trade_date: "2026-12-10",
      report_id: "00000000-0000-0000-0000-000000000006",
    },
  ],
};

describe("useAllocationReport", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getDraft).mockResolvedValue({ success: true, data: SAMPLE_DRAFT });
    vi.mocked(getHistory).mockResolvedValue({
      success: true,
      data: SAMPLE_HISTORY,
    });
    vi.mocked(approveReport).mockResolvedValue({
      success: true,
      data: {
        sequence: 7,
        reportId: "00000000-0000-0000-0000-000000000007",
        tradeDate: "2026-12-11",
      },
    });
  });

  it("uses prefetched initial draft without calling getDraft on mount and clones cachedDraft JSON", () => {
    const mutableDraftInput: ReportDraft = JSON.parse(
      JSON.stringify(SAMPLE_DRAFT),
    );
    const { result } = renderHook(() =>
      useAllocationReport({ draft: mutableDraftInput, error: null }),
    );

    expect(result.current.loading).toBe(false);
    expect(getDraft).not.toHaveBeenCalled();
    expect(getHistory).not.toHaveBeenCalled();
    expect(result.current.draft).toEqual(SAMPLE_DRAFT);
    expect(result.current.cachedDraft).toEqual(SAMPLE_DRAFT.draft);
    expect(result.current.cachedDraft).not.toBe(mutableDraftInput.draft);
  });

  it("loads draft on mount when no initial argument is provided and caches SnapshotView JSON", async () => {
    const { result } = renderHook(() => useAllocationReport());

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(getDraft).toHaveBeenCalledTimes(1);
    expect(getHistory).not.toHaveBeenCalled();
    expect(result.current.draft?.snapshotTradeDates).toEqual(["2026-12-10"]);
    expect(result.current.draft?.sourceDay).toBe("2026-12-10");
    expect(result.current.draft?.draftOpenHkt).toBe("17:00");
    expect(result.current.draft?.activityDays).toEqual([
      "2026-12-10",
      "2026-12-09",
    ]);
    expect(result.current.draft?.usHolidays).toEqual(["2026-12-25"]);
    expect(result.current.cachedDraft).toEqual(SAMPLE_DRAFT.draft);
    expect(result.current.pickedDay).toBeNull();
  });

  it("passes cached SnapshotView JSON to approveReport (no draftDigest) and reloads draft snapshots", async () => {
    const mutableFetched: ReportDraft = JSON.parse(JSON.stringify(SAMPLE_DRAFT));
    vi.mocked(getDraft).mockResolvedValueOnce({
      success: true,
      data: mutableFetched,
    });

    const { result } = renderHook(() => useAllocationReport());
    await waitFor(() => expect(result.current.loading).toBe(false));

    // Mutate the original object reference after fetch to prove request-time JSON clone is sent
    mutableFetched.draft!.fa_master = "MUTATED";

    vi.mocked(getDraft).mockResolvedValueOnce({
      success: true,
      data: {
        ...SAMPLE_DRAFT,
        snapshots: [SIGNED_SNAPSHOT],
      },
    });

    let outcome: { success: boolean } | undefined;
    await act(async () => {
      outcome = await result.current.approve();
    });

    expect(outcome?.success).toBe(true);
    expect(approveReport).toHaveBeenCalledTimes(1);
    expect(approveReport).toHaveBeenCalledWith(SAMPLE_DRAFT.draft);
    expect(result.current.draft?.snapshots).toHaveLength(1);
    expect(result.current.draft?.snapshots[0].report_id).toBe(
      "00000000-0000-0000-0000-000000000007",
    );
    expect(result.current.draft?.snapshots[0].approved_by_name).toBe("Alice PM");
  });

  it("returns failure without calling approveReport when cachedDraft is null", async () => {
    const { result } = renderHook(() =>
      useAllocationReport({
        draft: { ...SAMPLE_DRAFT, draft: null, activityMissing: true },
        error: null,
      }),
    );

    let outcome: { success: boolean; error?: string } | undefined;
    await act(async () => {
      outcome = await result.current.approve();
    });

    expect(outcome).toEqual({ success: false, error: "No draft to approve." });
    expect(approveReport).not.toHaveBeenCalled();
  });

  it("fetches ReportHistory snapshots array by trade date when pickedDay is set and clears when reset to null", async () => {
    const { result } = renderHook(() =>
      useAllocationReport({ draft: SAMPLE_DRAFT, error: null }),
    );

    act(() => result.current.setPickedDay("2026-12-10"));
    await waitFor(() => expect(result.current.historyLoading).toBe(false));
    expect(getHistory).toHaveBeenCalledWith("2026-12-10");
    expect(result.current.history?.tradeDate).toBe("2026-12-10");
    expect(result.current.history?.snapshots).toHaveLength(1);
    expect(result.current.history?.snapshots[0].sequence).toBe(6);
    expect(result.current.history?.snapshots[0].approved_by_name).toBe("Alice PM");

    act(() => result.current.setPickedDay(null));
    expect(result.current.pickedDay).toBeNull();
    expect(result.current.history).toBeNull();
  });
});
