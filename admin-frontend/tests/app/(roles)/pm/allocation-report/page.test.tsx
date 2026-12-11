import { fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/hooks/api/useAllocationReport", () => ({
  useAllocationReport: vi.fn(),
}));
vi.mock("@/hooks/usePageAccess", () => ({
  useCanEdit: vi.fn(),
}));

import AllocationReportPage from "@/app/(roles)/pm/allocation-report/page";
import { useAllocationReport } from "@/hooks/api/useAllocationReport";
import { useCanEdit } from "@/hooks/usePageAccess";
import type { ReportContent, ReportDraft, ReportHistory, SnapshotView } from "@/lib/pm/allocationReport";

const CONTENT: ReportContent = {
  fa_master: "F9999999",
  models: [{ model_code: "DIV", capital_total_usd: 1_500_000, account_count: 1 }],
  accounts: [
    {
      ib_account: "U1000001",
      client_ref: "C-1ABCDEF",
      model_code: "DIV",
      capital_usd: 1_500_000,
      account_value_usd: 1_520_000,
      status: "active",
      effective_from: "2026-06-16",
      permissions: ["stocks", "options"],
      mandate_ok: true,
      change: "none",
    },
  ],
};

const SNAPSHOT: SnapshotView = {
  sequence: 12,
  reportId: "00000000-0000-0000-0000-000000000012",
  tradeDate: "2026-06-16",
  sourceDay: "2026-06-15",
  createdAt: "2026-06-16T09:10:00+08:00",
  approvedBy: "alice.pm",
  content: CONTENT,
  pc: null,
};

const BASE_DRAFT: ReportDraft = {
  tradeDate: "2026-06-16",
  sourceDay: "2026-06-15",
  nonTradingDay: null,
  activityMissing: false,
  deadlineHkt: "17:00",
  content: CONTENT,
  draftDigest: "a".repeat(64),
  errors: [],
  warnings: [],
  activityDays: ["2026-06-15", "2026-06-12"],
  usHolidays: ["2026-06-19"], // Juneteenth Friday
  latestSnapshot: null,
};

function setupHook(overrides: Partial<ReturnType<typeof useAllocationReport>> = {}) {
  const setPickedDay = vi.fn();
  vi.mocked(useAllocationReport).mockReturnValue({
    draft: BASE_DRAFT,
    history: null,
    pickedDay: null,
    setPickedDay,
    loading: false,
    historyLoading: false,
    error: null,
    historyError: null,
    reload: vi.fn(),
    approve: vi.fn(),
    ...overrides,
  });
  return { setPickedDay };
}

describe("AllocationReportPage", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useCanEdit).mockReturnValue(true);
  });
  afterEach(() => {
    vi.useRealTimers();
  });

  it("removes Sent reports card and configures discrete-only HKT DateControl with activityDays and US holidays", () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-22T03:00:00Z")); // Mon 22 Jun 2026 11:00 HKT
    const { setPickedDay } = setupHook();

    render(<AllocationReportPage />);
    expect(screen.queryByText("Sent reports")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Approve & sign/i })).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Current draft" }));
    expect(screen.queryByText("Select range")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "15" }).querySelector(".bg-primary-container")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "19" })).toBeDisabled(); // 2026-06-19 US holiday

    fireEvent.click(screen.getByRole("button", { name: "12" }));
    expect(setPickedDay).toHaveBeenCalledWith("2026-06-12");
  });

  it("renders dedicated no-draft fallback screen on US holidays/weekends without Approve & sign or draft tables", () => {
    setupHook({
      draft: {
        ...BASE_DRAFT,
        tradeDate: null,
        sourceDay: null,
        nonTradingDay: "2026-01-19",
        content: null,
        draftDigest: null,
        latestSnapshot: null,
      },
    });

    render(<AllocationReportPage />);
    expect(screen.queryByRole("button", { name: /Approve & sign/i })).not.toBeInTheDocument();
    expect(screen.queryByText("U1000001")).not.toBeInTheDocument();
    expect(screen.getByText(/No allocation report due/i)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Current draft" })).toBeInTheDocument();
  });

  it("opens PC status popup cleanly when snapshot has not been checked by PC yet (pc === null)", () => {
    setupHook({
      draft: { ...BASE_DRAFT, latestSnapshot: SNAPSHOT },
    });

    render(<AllocationReportPage />);
    const trigger = screen.getByRole("button", { name: /Waiting for PC/i });
    fireEvent.click(trigger);

    expect(screen.getByText(/Not checked yet/i)).toBeInTheDocument();
    expect(screen.getByText(/00000000-0000-0000-0000-000000000012/)).toBeInTheDocument();
  });

  it("opens PC status popup rendering checked time and monospace field-prefixed errors and warnings", () => {
    setupHook({
      draft: {
        ...BASE_DRAFT,
        latestSnapshot: {
          ...SNAPSHOT,
          pc: {
            status: "rejected",
            checkedAt: "2026-06-16T09:20:00+08:00",
            errors: [
              "file.approved_by: must be a different person from prepared_by",
              "accounts[0].capital_usd: 100,000 is below the DIV minimum of 500,000",
            ],
            warnings: [
              "accounts[1]: value at IB 400,000 is below 90% of its capital 500,000; a person decides before sizes change",
              "file.sequence: jumped from 141 to 143",
            ],
          },
        },
      },
    });

    render(<AllocationReportPage />);
    fireEvent.click(screen.getByRole("button", { name: /Rejected/i }));

    expect(screen.getByText("accounts[0].capital_usd")).toBeInTheDocument();
    expect(screen.getByText(/100,000 is below the DIV minimum of 500,000/)).toBeInTheDocument();
    expect(screen.getByText("file.sequence")).toBeInTheDocument();
    expect(screen.getByText(/jumped from 141 to 143/)).toBeInTheDocument();
  });

  it("renders historical snapshot read-only with UTC-safe date label and resets back to current draft", () => {
    const hist: ReportHistory = {
      sourceDay: "2026-06-09",
      tradeDate: "2026-06-10",
      activityDays: ["2026-06-15", "2026-06-09"],
      snapshot: { ...SNAPSHOT, sequence: 9, tradeDate: "2026-06-10", sourceDay: "2026-06-09" },
    };
    const { setPickedDay } = setupHook({
      pickedDay: "2026-06-09",
      history: hist,
    });

    render(<AllocationReportPage />);
    expect(screen.queryByRole("button", { name: /Approve & sign/i })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: /9 Jun 2026/ })).toBeInTheDocument();
    expect(screen.getByText("U1000001")).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Back to current draft/i }));
    expect(setPickedDay).toHaveBeenCalledWith(null);
  });

  it("renders empty historical state when no snapshot was approved for pickedDay", () => {
    setupHook({
      pickedDay: "2026-06-09",
      history: {
        sourceDay: "2026-06-09",
        tradeDate: "2026-06-10",
        activityDays: ["2026-06-15", "2026-06-09"],
        snapshot: null,
      },
    });

    render(<AllocationReportPage />);
    expect(screen.getByText(/No approved snapshot/i)).toBeInTheDocument();
  });
});
