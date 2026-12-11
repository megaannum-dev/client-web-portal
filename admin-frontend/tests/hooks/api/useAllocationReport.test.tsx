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
import type { ReportDraft, ReportHistory, SnapshotView } from "@/lib/pm/allocationReport";

const SAMPLE_SNAPSHOT: SnapshotView = {
  sequence: 7,
  reportId: "00000000-0000-0000-0000-000000000007",
  tradeDate: "2026-12-11",
  sourceDay: "2026-12-10",
  createdAt: "2026-12-11T09:15:00+08:00",
  approvedBy: "alice.pm",
  content: {
    fa_master: "F9999999",
    models: [{ model_code: "DIV", capital_total_usd: 1_000_000, account_count: 1 }],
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
  },
  pc: null,
};

const SAMPLE_DRAFT: ReportDraft = {
  tradeDate: "2026-12-11",
  sourceDay: "2026-12-10",
  nonTradingDay: null,
  activityMissing: false,
  deadlineHkt: "17:00",
  content: SAMPLE_SNAPSHOT.content,
  draftDigest: "d".repeat(64),
  errors: [],
  warnings: [],
  activityDays: ["2026-12-10", "2026-12-09"],
  usHolidays: ["2026-12-25"],
  latestSnapshot: null,
};

const SAMPLE_HISTORY: ReportHistory = {
  sourceDay: "2026-12-09",
  tradeDate: "2026-12-10",
  activityDays: ["2026-12-10", "2026-12-09"],
  snapshot: { ...SAMPLE_SNAPSHOT, sequence: 6, tradeDate: "2026-12-10", sourceDay: "2026-12-09" },
};

describe("useAllocationReport", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(getDraft).mockResolvedValue({ success: true, data: SAMPLE_DRAFT });
    vi.mocked(getHistory).mockResolvedValue({ success: true, data: SAMPLE_HISTORY });
    vi.mocked(approveReport).mockResolvedValue({
      success: true,
      data: { sequence: 7, reportId: SAMPLE_SNAPSHOT.reportId, tradeDate: "2026-12-11" },
    });
  });

  it("loads draft on mount without calling getHistory", async () => {
    const { result } = renderHook(() => useAllocationReport());

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(getDraft).toHaveBeenCalledTimes(1);
    expect(getHistory).not.toHaveBeenCalled();
    expect(result.current.draft?.activityDays).toEqual(["2026-12-10", "2026-12-09"]);
    expect(result.current.draft?.usHolidays).toEqual(["2026-12-25"]);
    expect(result.current.pickedDay).toBeNull();
  });

  it("fetches history when pickedDay is set and clears when reset to null", async () => {
    const { result } = renderHook(() => useAllocationReport());
    await waitFor(() => expect(result.current.loading).toBe(false));

    act(() => result.current.setPickedDay("2026-12-09"));
    await waitFor(() => expect(result.current.historyLoading).toBe(false));
    expect(getHistory).toHaveBeenCalledWith("2026-12-09");
    expect(result.current.history?.snapshot?.sequence).toBe(6);

    act(() => result.current.setPickedDay(null));
    expect(result.current.pickedDay).toBeNull();
    expect(result.current.history).toBeNull();
  });

  it("reloads draft after approve() succeeds so latestSnapshot updates", async () => {
    const { result } = renderHook(() => useAllocationReport());
    await waitFor(() => expect(result.current.loading).toBe(false));

    vi.mocked(getDraft).mockResolvedValueOnce({
      success: true,
      data: { ...SAMPLE_DRAFT, latestSnapshot: SAMPLE_SNAPSHOT },
    });

    let outcome: { success: boolean } | undefined;
    await act(async () => {
      outcome = await result.current.approve();
    });

    expect(outcome?.success).toBe(true);
    expect(approveReport).toHaveBeenCalledWith("2026-12-11", "d".repeat(64));
    expect(result.current.draft?.latestSnapshot?.sequence).toBe(7);
  });
});
