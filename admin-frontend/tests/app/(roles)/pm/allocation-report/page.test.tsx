import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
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
    { model_code: "ALPHA", capital_total_usd: 500_000, account_count: 1 },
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
    {
      ib_account: "U1000002",
      client_ref: "C-2ABCDEF",
      model_code: "ALPHA",
      capital_usd: 500_000,
      account_value_usd: 510_000,
      status: "active",
      effective_from: "2026-06-16",
      permissions: ["stocks"],
      mandate_ok: true,
      change: "none",
    },
  ],
};

const SIGNED_BASE: SnapshotView = {
  ...VALID_UNSIGNED_DRAFT,
  report_id: "00000000-0000-0000-0000-000000000012",
  as_of: "2026-06-16T09:10:00+08:00",
  approved_by: "11111111-1111-1111-1111-111111111111",
  approved_by_name: "Alice Wong",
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
  draftOpenHkt: "17:00",
  deadlineHkt: "18:00",
  sourceDay: "2026-06-15",
  activityDays: ["2026-06-15", "2026-06-12"],
  snapshotTradeDates: ["2026-06-15", "2026-06-12"],
  usHolidays: ["2026-06-19"],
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

  it("renders current open draft header, Validation + Open for review controls, HKT DateControl without Clear/greyed legend, and enables Approve & sign", async () => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date("2026-06-22T03:00:00Z")); // Mon 22 Jun 2026 11:00 HKT

    const page = await AllocationReportPage();
    render(page);

    expect(getDraft).toHaveBeenCalledTimes(1);
    expect(
      screen.getByText("Current Draft · Open for Review"),
    ).toBeInTheDocument();
    expect(screen.getByText(/Current draft · IB Activity Report/i)).toBeInTheDocument();
    expect(screen.getByText("18:00 HKT")).toBeInTheDocument();
    expect(screen.getByText("Expected Approval by:")).toBeInTheDocument();
    expect(screen.getByText("Open for review")).toBeInTheDocument();
    expect(screen.queryByText(/Schema warnings/i)).not.toBeInTheDocument();
    expect(screen.queryByText("Sent reports")).not.toBeInTheDocument();

    // Clicking Validation opens the server-side validation modal with passing check
    fireEvent.click(screen.getByRole("button", { name: /Validation/i }));
    expect(
      screen.getByText("All server-side checks passed"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);

    const approveBtn = screen.getByRole("button", { name: /Approve & sign/i });
    expect(approveBtn).toBeEnabled();

    // Open DateControl calendar
    fireEvent.click(screen.getByRole("button", { name: "Current draft" }));
    expect(screen.queryByText("Select range")).not.toBeInTheDocument();
    expect(screen.queryByText("Clear")).not.toBeInTheDocument();
    expect(screen.queryByText(/Greyed =/i)).not.toBeInTheDocument();
    expect(screen.getByText("Has approved snapshot")).toBeInTheDocument();
    expect(
      screen
        .getByRole("button", { name: "15" })
        .querySelector(".bg-primary-container"),
    ).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "19" })).toBeDisabled(); // 2026-06-19 US holiday
  });

  it("supports clicking Model Allocation bento cards to filter the Accounts table and clearing the filter", async () => {
    const page = await AllocationReportPage();
    render(page);

    expect(screen.getByText("Accounts (2)")).toBeInTheDocument();
    expect(screen.getByText("U1000001")).toBeInTheDocument();
    expect(screen.getByText("U1000002")).toBeInTheDocument();

    // Click DIV model card
    const divCard = screen.getByRole("button", { name: /DIV/i });
    fireEvent.click(divCard);

    expect(screen.getByText("Accounts (1)")).toBeInTheDocument();
    expect(screen.getByText("U1000001")).toBeInTheDocument();
    expect(screen.queryByText("U1000002")).not.toBeInTheDocument();

    const clearChip = screen.getByRole("button", { name: /Model: DIV/i });
    expect(clearChip).toBeInTheDocument();

    fireEvent.click(clearChip);
    expect(screen.getByText("Accounts (2)")).toBeInTheDocument();
    expect(screen.getByText("U1000002")).toBeInTheDocument();
  });

  it("attaches server-side schema warnings in page.tsx, surfaces them via ValidationIconButton modal, and keeps Approve & sign enabled", async () => {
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

    // No inline yellow banner
    expect(
      screen.queryByText(/Schema warnings \(2\) — approval remains enabled/i),
    ).not.toBeInTheDocument();

    // Problematic cell is highlighted in orange
    const badCell = screen.getByText("BAD").closest("td")!;
    expect(badCell.className).toContain("bg-primary-fixed");

    // Validation button shows badge count 3 and opens detail modal with semantic refLabels
    const valBtn = screen.getByRole("button", { name: /Validation/i });
    expect(within(valBtn).getByText("3")).toBeInTheDocument();
    fireEvent.click(valBtn);

    expect(
      screen.getByText("Server-side validation warnings (3)"),
    ).toBeInTheDocument();
    expect(
      screen.getAllByText("Model Allocation").length,
    ).toBeGreaterThanOrEqual(2);
    expect(screen.getByText("BAD · Account")).toBeInTheDocument();
    expect(screen.getByText("BAD · Model")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);

    const approveBtn = screen.getByRole("button", { name: /Approve & sign/i });
    expect(approveBtn).toBeEnabled();
    fireEvent.click(approveBtn);

    expect(
      screen.getByText(
        "A signed report cannot be changed; a trade date still accepts further snapshots while open.",
      ),
    ).toBeInTheDocument();
    expect(screen.getByText("3 validation issues detected")).toBeInTheDocument();
    expect(screen.getByText("BAD · Account")).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Go back & fix" }),
    ).toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: /Approve anyway/i }));

    await waitFor(() => {
      expect(approveReport).toHaveBeenCalledWith(
        expect.objectContaining({
          sequence: 12,
          trade_date: "2026-06-16",
        }),
      );
    });
    expect(mockRefresh).toHaveBeenCalledTimes(1);
  });

  it("renders waiting-for-draft-opening empty state at 17:00 HKT when activity is missing", async () => {
    vi.mocked(getDraft).mockResolvedValue({
      success: true,
      data: {
        ...BASE_DRAFT_OUT,
        draft: null,
        activityMissing: true,
        draftOpenHkt: "17:00",
      },
    });

    const page = await AllocationReportPage();
    render(page);

    expect(
      screen.getAllByText("Waiting for draft opening at 17:00 HKT").length,
    ).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("button", { name: /Approve & sign/i })).toBeDisabled();
    expect(screen.queryByText("U1000001")).not.toBeInTheDocument();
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
    expect(
      screen.getByText("No allocation report due for 19 Jan 2026"),
    ).toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: "Current draft" }),
    ).toBeInTheDocument();
  });

  it("supports historical mode with ascending snapshot pagination (1, 2, 3), PcStatusTag + ValidationIconButton modals, approver display name, and empty historical state", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-06-22T03:00:00Z"));

    const histSnap1: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 10,
      trade_date: "2026-06-15",
      report_id: "00000000-0000-0000-0000-000000000010",
      approved_by: "uuid-alice",
      approved_by_name: "Alice Wong",
      pc: null,
      schemaWarnings: [
        { path: "accounts[0].cash_date", message: "cash_date omitted" },
      ],
      accounts: [
        {
          ...VALID_UNSIGNED_DRAFT.accounts[0],
          ib_account: "U2222222",
          client_ref: "C-SNAP1",
        },
      ],
    };
    const histSnap2: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 9,
      trade_date: "2026-06-15",
      report_id: "00000000-0000-0000-0000-000000000009",
      approved_by: "uuid-bob",
      approved_by_name: "Bob Chan",
      pc: {
        status: "rejected",
        checkedAt: "2026-06-15T18:20:00+08:00",
        errors: [
          "accounts[0].capital_usd: 100,000 is below the DIV minimum of 500,000",
        ],
        warnings: ["file.sequence: jumped from 7 to 9"],
      },
      schemaWarnings: [],
      accounts: [
        {
          ...VALID_UNSIGNED_DRAFT.accounts[0],
          ib_account: "U1111111",
          client_ref: "C-SNAP2",
        },
      ],
    };
    const histSnap3: SnapshotView = {
      ...SIGNED_BASE,
      sequence: 8,
      trade_date: "2026-06-15",
      report_id: "00000000-0000-0000-0000-000000000008",
      approved_by: "uuid-carol",
      approved_by_name: "Carol Lee",
      pc: {
        status: "accepted",
        checkedAt: "2026-06-15T18:05:00+08:00",
        errors: [],
        warnings: [],
      },
      schemaWarnings: [],
      accounts: [
        {
          ...VALID_UNSIGNED_DRAFT.accounts[0],
          ib_account: "U3333333",
          client_ref: "C-SNAP3",
        },
      ],
    };

    const multiHistory: ReportHistory = {
      sourceDay: "2026-06-12",
      tradeDate: "2026-06-15",
      snapshots: [histSnap1, histSnap2, histSnap3],
    };
    const emptyHistory: ReportHistory = {
      sourceDay: "2026-06-10",
      tradeDate: "2026-06-11",
      snapshots: [],
    };

    vi.mocked(getHistory).mockImplementation(async (day: string) => ({
      success: true,
      data: day === "2026-06-15" ? multiHistory : emptyHistory,
    }));

    const page = await AllocationReportPage();
    render(page);

    // Pick 2026-06-15 in DateControl
    fireEvent.click(screen.getByRole("button", { name: "Current draft" }));
    fireEvent.click(screen.getByRole("button", { name: "15" }));

    await waitFor(() => {
      expect(getHistory).toHaveBeenCalledWith("2026-06-15");
      expect(screen.getByText("U2222222")).toBeInTheDocument();
    });

    expect(
      screen.getByText("Historical Snapshots · Read Only"),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole("button", { name: /Approve & sign/i }),
    ).not.toBeInTheDocument();
    expect(
      screen.getByRole("button", { name: /Back to current draft/i }),
    ).toBeInTheDocument();

    // Header metadata strip shows sourceDay, short report_id, sequence, approved_by_name, trade_date
    expect(
      screen.getByText(/Historical view · IB Activity Report/i),
    ).toBeInTheDocument();
    expect(screen.getByText("2026-06-12")).toBeInTheDocument();
    expect(screen.getByText("00000010")).toBeInTheDocument();
    expect(screen.getByText("#10")).toBeInTheDocument();
    expect(screen.getByText("Alice Wong")).toBeInTheDocument();

    // Open Validation modal for snapshot 1
    fireEvent.click(screen.getByRole("button", { name: /Validation/i }));
    expect(screen.getByText("accounts[0].cash_date")).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);

    // Open PC Status modal for snapshot 1
    fireEvent.click(screen.getByRole("button", { name: /Waiting for PC/i }));
    expect(screen.getByText(/Not checked yet/i)).toBeInTheDocument();
    expect(
      screen.getByText("00000000-0000-0000-0000-000000000010"),
    ).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);

    // Pagination bar uses ascending 1, 2, 3 and shows 1 / 3
    const pagination = screen.getByRole("group", {
      name: "Snapshot pagination",
    });
    expect(within(pagination).getByText("1 / 3")).toBeInTheDocument();
    expect(within(pagination).getByRole("button", { name: "1" })).toBeInTheDocument();
    expect(within(pagination).getByRole("button", { name: "2" })).toBeInTheDocument();
    expect(within(pagination).getByRole("button", { name: "3" })).toBeInTheDocument();

    // Switch to snapshot 2 via ascending pill "2"
    fireEvent.click(within(pagination).getByRole("button", { name: "2" }));
    expect(screen.getByText("U1111111")).toBeInTheDocument();
    expect(screen.queryByText("U2222222")).not.toBeInTheDocument();
    expect(screen.getByText("Bob Chan")).toBeInTheDocument();
    expect(within(pagination).getByText("2 / 3")).toBeInTheDocument();

    // Open Rejected PC Status modal for snapshot 2
    fireEvent.click(screen.getByRole("button", { name: /Rejected/i }));
    expect(
      screen.getByText("00000000-0000-0000-0000-000000000009"),
    ).toBeInTheDocument();
    expect(screen.getByText("accounts[0] · Capital Usd")).toBeInTheDocument();
    expect(
      screen.getByText(/100,000 is below the DIV minimum of 500,000/),
    ).toBeInTheDocument();
    fireEvent.click(screen.getAllByRole("button", { name: "Close" })[0]);

    // Pick 2026-06-11 (empty snapshots)
    fireEvent.click(screen.getByRole("button", { name: /15 Jun 2026/i }));
    fireEvent.click(screen.getByRole("button", { name: "11" }));

    await waitFor(() => {
      expect(getHistory).toHaveBeenCalledWith("2026-06-11");
      expect(
        screen.getByText("No portfolio report for 11 Jun 2026"),
      ).toBeInTheDocument();
      expect(
        screen.getByText(
          "No portfolio report was prepared for trade date 2026-06-11",
        ),
      ).toBeInTheDocument();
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

  it("formats Entity.snake_case_field in PC Status modal as bold Entity · Title Case", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    vi.setSystemTime(new Date("2026-06-22T03:00:00Z"));

    vi.mocked(getHistory).mockResolvedValueOnce({
      success: true,
      data: {
        sourceDay: "2026-06-12",
        tradeDate: "2026-06-15",
        snapshots: [
          {
            ...SIGNED_BASE,
            sequence: 5,
            trade_date: "2026-06-15",
            pc: {
              status: "rejected",
              checkedAt: "2026-06-15T18:10:00+08:00",
              errors: [
                "U17935787.mandate_ok: Discretionary mandate flag is false; PC cannot stage allocation.",
              ],
              warnings: [
                "U17935787.capital_usd: Allocated capital exceeds current IB NAV.",
              ],
            },
          },
        ],
      },
    });

    const page = await AllocationReportPage();
    render(page);

    fireEvent.click(screen.getByRole("button", { name: "Current draft" }));
    fireEvent.click(screen.getByRole("button", { name: "15" }));
    await waitFor(() => expect(screen.getByText("#5")).toBeInTheDocument());

    fireEvent.click(screen.getByRole("button", { name: /Rejected/i }));
    const mandateHeading = screen.getByText("U17935787 · Mandate Ok");
    expect(mandateHeading).toHaveClass("font-bold", "text-on-surface");
    expect(mandateHeading).not.toHaveClass("font-mono");
    expect(screen.getByText("U17935787 · Capital Usd")).toBeInTheDocument();
  });
});
