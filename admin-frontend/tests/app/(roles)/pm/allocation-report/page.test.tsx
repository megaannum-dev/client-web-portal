import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mockRefresh = vi.fn();
const mockToastError = vi.fn();
const mockToastSuccess = vi.fn();

vi.mock("sonner", () => ({
  toast: {
    error: (...args: unknown[]) => mockToastError(...args),
    success: (...args: unknown[]) => mockToastSuccess(...args),
  },
}));
vi.mock("next/navigation", () => ({
  useRouter: () => ({ refresh: mockRefresh }),
}));
vi.mock("@/app/(roles)/pm/allocation-report/actions", () => ({
  getDraft: vi.fn(),
  getHistory: vi.fn(),
  approveReport: vi.fn(),
}));
vi.mock("@/hooks/usePageAccess", () => ({
  useCanEdit: vi.fn(),
}));

import AllocationReportPage from "@/app/(roles)/pm/allocation-report/page";
import {
  approveReport,
  getDraft,
  getHistory,
} from "@/app/(roles)/pm/allocation-report/actions";
import { useCanEdit } from "@/hooks/usePageAccess";
import type {
  ReportDraft,
  ReportHistory,
  SnapshotView,
} from "@/lib/pm/allocationReport";

const VALID_UNSIGNED_DRAFT: SnapshotView = {
  schema_version: "1.0",
  report_type: "allocation_report",
  sequence: 12,
  trade_date: "2026-06-16",
  fa_master: "F9999999",
  prepared_by: "crm-system",
  models: [
    { model_code: "DIV", capital_total_usd: 1_500_000, account_count: 1 },
  ],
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

const SIGNED_BASE: SnapshotView = {
  ...VALID_UNSIGNED_DRAFT,
  report_id: "00000000-0000-0000-0000-000000000012",
  as_of: "2026-06-16T09:10:00+08:00",
  approved_by: "alice.pm",
  integrity: {
    body_sha256: "b".repeat(64),
    key_id: "crm-prod-1",
    signature: "sig-12",
  },
  pc: null,
};

const BASE_DRAFT_OUT: ReportDraft = {
  draft: VALID_UNSIGNED_DRAFT,
  snapshots: [],
  activityMissing: false,
  nonTradingDay: null,
  deadlineHkt: "17:00",
  activityDays: ["2026-06-15", "2026-06-12"],
  usHolidays: ["2026-06-19"], // Juneteenth Friday
};

describe("AllocationReportPage (RSC + Client Shell)", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    vi.mocked(useCanEdit).mockReturnValue(true);
    vi.mocked(getDraft).mockResolvedValue({
      success: true,
      data: BASE_DRAFT_OUT,
    });
    vi.mocked(approveReport).mockResolvedValue({
      success: true,
      data: {
        sequence: 12,
        reportId: "00000000-0000-0000-0000-000000000012",
        tradeDate: "2026-06-16",
      },
    });
  });

  afterEach(() => {
    vi.useRealTimers();
  });

  it("valid unsigned live draft renders 0 schema warnings, removes Sent reports, configures HKT DateControl, and enables Approve & sign", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-22T03:00:00Z")); // Mon 22 Jun 2026 11:00 HKT

    const page = await AllocationReportPage();
    render(page);

    expect(getDraft).toHaveBeenCalledTimes(1);
    expect(screen.queryByText(/Schema warnings/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Sent reports")).not.toBeInTheDocument();

    const approveBtn = screen.getByRole("button", { name: /Approve & sign/i });
    expect(approveBtn).toBeEnabled();

    fireEvent.click(screen.getByRole("button", { name: "Current draft" }));
    expect(screen.queryByText("Select range")).not.toBeInTheDocument();
    expect(
      screen
        .getByRole("button", { name: "15" })
        .querySelector(".bg-primary-container"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "19" })).toBeDisabled(); // 2026-06-19 US holiday
  });

  it("schema-invalid live draft renders server-side soft schema warnings while keeping Approve & sign enabled and posting cached SnapshotView JSON", async () => {
    const invalidDraft: SnapshotView = {
      ...VALID_UNSIGNED_DRAFT,
      models: [],
      accounts: [
        {
          ...VALID_UNSIGNED_DRAFT.accounts[0],
          ib_account: "BAD",
        },
      ],
    };
    vi.mocked(getDraft).mockResolvedValue({
      success: true,
      data: {
        ...BASE_DRAFT_OUT,
        draft: invalidDraft,
      },
    });

    const page = await AllocationReportPage();
    render(page);

    expect(
      screen.getByText(/Schema warnings \(2\) — approval remains enabled/i),
    ).toBeInTheDocument();
    expect(screen.getByText("models")).toBeInTheDocument();
    expect(screen.getByText("accounts[0].ib_account")).toBeInTheDocument();

    const approveBtn = screen.getByRole("button", { name: /Approve & sign/i });
    expect(approveBtn).toBeEnabled();

    fireEvent.click(approveBtn);

    expect(
      screen.getByText(
        "A signed report cannot be changed; a trade date still accepts further snapshots while open.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText(/with 2 schema warning\(s\)/i)).toBeInTheDocument();

    const modalButtons = screen.getAllByRole("button", {
      name: /Approve & sign/i,
    });
    fireEvent.click(modalButtons[modalButtons.length - 1]);

    await waitFor(() => {
      expect(approveReport).toHaveBeenCalledWith(invalidDraft);
    });
    expect(mockRefresh).toHaveBeenCalledTimes(1);
  });

  it("renders dedicated no-draft fallback screen on US holidays/weekends without Approve & sign or draft tables", async () => {
    vi.mocked(getDraft).mockResolvedValue({
      success: true,
      data: {
        ...BASE_DRAFT_OUT,
        draft: null,
        snapshots: [],
        nonTradingDay: "2026-01-19",
      },
    });

    const page = await AllocationReportPage();
    render(page);

    expect(
      screen.queryByRole("button", { name: /Approve & sign/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("U1000001")).not.toBeInTheDocument();
    expect(screen.getByText(/No allocation report due/i)).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Current draft" }),
    ).toBeInTheDocument();
  });

  it("renders multiple stored snapshots newest-first on an open trade date, opens PC detail popups, and keeps Approve & sign enabled even with an accepted snapshot", async () => {
    const newestUnchecked: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 12,
      report_id: "00000000-0000-0000-0000-000000000099",
      approved_by: "bob.pm",
      pc: null,
    };
    const middleAccepted: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 12,
      report_id: "00000000-0000-0000-0000-000000000088",
      approved_by: "alice.pm",
      pc: {
        status: "accepted",
        checkedAt: "2026-06-16T10:00:00+08:00",
        errors: [],
        warnings: [],
      },
    };
    const oldestRejected: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 12,
      report_id: "00000000-0000-0000-0000-000000000077",
      approved_by: "carol.pm",
      pc: {
        status: "rejected",
        checkedAt: "2026-06-16T09:20:00+08:00",
        errors: [
          "file.approved_by: must be a different person from prepared_by",
          "accounts[0].capital_usd: 100,000 is below the DIV minimum of 500,000",
        ],
        warnings: ["file.sequence: jumped from 141 to 143"],
      },
    };

    vi.mocked(getDraft).mockResolvedValue({
      success: true,
      data: {
        ...BASE_DRAFT_OUT,
        snapshots: [newestUnchecked, middleAccepted, oldestRejected],
      },
    });

    const page = await AllocationReportPage();
    render(page);

    // Approve & sign MUST stay enabled even when an accepted snapshot already exists for the open trade date
    expect(
      screen.getByRole("button", { name: /Approve & sign/i }),
    ).toBeEnabled();

    // Verify newest-first ordering in the DOM
    const waitingBtn = screen.getByRole("button", { name: /Waiting for PC/i });
    const acceptedBtn = screen.getByRole("button", { name: /Accepted/i });
    const rejectedBtn = screen.getByRole("button", { name: /Rejected/i });
    expect(
      waitingBtn.compareDocumentPosition(acceptedBtn) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();
    expect(
      acceptedBtn.compareDocumentPosition(rejectedBtn) &
        Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy();

    // Open unchecked snapshot detail modal
    fireEvent.click(waitingBtn);
    expect(screen.getByText(/Not checked yet/i)).toBeInTheDocument();
    expect(
      screen.getByText("00000000-0000-0000-0000-000000000099"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);

    // Open rejected snapshot detail modal with monospace field-prefixed errors & warnings
    fireEvent.click(rejectedBtn);
    expect(
      screen.getByText("00000000-0000-0000-0000-000000000077"),
    ).toBeInTheDocument();
    expect(screen.getByText("accounts[0].capital_usd")).toBeInTheDocument();
    expect(
      screen.getByText(/100,000 is below the DIV minimum of 500,000/),
    ).toBeInTheDocument();
    expect(screen.getByText("file.sequence")).toBeInTheDocument();
    expect(screen.getByText(/jumped from 141 to 143/)).toBeInTheDocument();
  });

  it("supports historical mode with multiple snapshots (newest-first, switchable table) and empty historical state", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-06-22T03:00:00Z"));

    const histNewest: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 10,
      trade_date: "2026-06-15",
      report_id: "00000000-0000-0000-0000-000000000010",
      accounts: [
        {
          ...VALID_UNSIGNED_DRAFT.accounts[0],
          ib_account: "U2222222",
          client_ref: "C-NEWEST1",
        },
      ],
    };
    const histOlder: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 9,
      trade_date: "2026-06-15",
      report_id: "00000000-0000-0000-0000-000000000009",
      accounts: [
        {
          ...VALID_UNSIGNED_DRAFT.accounts[0],
          ib_account: "U1111111",
          client_ref: "C-OLDER01",
        },
      ],
    };

    const multiHistory: ReportHistory = {
      sourceDay: "2026-06-12",
      tradeDate: "2026-06-15",
      snapshots: [histNewest, histOlder],
    };
    const emptyHistory: ReportHistory = {
      sourceDay: "2026-06-11",
      tradeDate: "2026-06-12",
      snapshots: [],
    };

    vi.mocked(getHistory).mockImplementation(async (day: string) => ({
      success: true,
      data: day === "2026-06-12" ? multiHistory : emptyHistory,
    }));

    const page = await AllocationReportPage();
    render(page);

    // Pick 2026-06-12 in DateControl
    fireEvent.click(screen.getByRole("button", { name: "Current draft" }));
    fireEvent.click(screen.getByRole("button", { name: "12" }));

    await waitFor(() => {
      expect(getHistory).toHaveBeenCalledWith("2026-06-12");
      expect(screen.getByText("U2222222")).toBeInTheDocument();
    });

    expect(
      screen.queryByRole("button", { name: /Approve & sign/i }),
    ).not.toBeInTheDocument();
    expect(screen.queryByText("U1111111")).not.toBeInTheDocument();

    // Switch to the older historical snapshot
    fireEvent.click(screen.getByRole("button", { name: /View snapshot/i }));
    expect(screen.getByText("U1111111")).toBeInTheDocument();
    expect(screen.queryByText("U2222222")).not.toBeInTheDocument();

    // Pick 2026-06-11 (empty snapshots)
    fireEvent.click(screen.getByRole("button", { name: /12 Jun 2026/i }));
    fireEvent.click(screen.getByRole("button", { name: "11" }));

    await waitFor(() => {
      expect(getHistory).toHaveBeenCalledWith("2026-06-11");
      expect(screen.getByText(/No approved snapshot/i)).toBeInTheDocument();
    });

    // Back to current draft
    fireEvent.click(
      screen.getByRole("button", { name: /Back to current draft/i }),
    );
    expect(screen.getByText("U1000001")).toBeInTheDocument();
  });

  it("surfaces the backend HTTP_409 conflict detail instead of an obsolete digest message", async () => {
    vi.mocked(approveReport).mockResolvedValueOnce({
      success: false,
      code: "HTTP_409",
      error: "The draft trade date has already passed; reload and review again",
    });

    const page = await AllocationReportPage();
    render(page);

    fireEvent.click(screen.getByRole("button", { name: /Approve & sign/i }));
    const modalButtons = screen.getAllByRole("button", {
      name: /Approve & sign/i,
    });
    fireEvent.click(modalButtons[modalButtons.length - 1]);

    await waitFor(() => {
      expect(mockToastError).toHaveBeenCalledWith(
        "The draft trade date has already passed; reload and review again",
      );
    });
  });
});
