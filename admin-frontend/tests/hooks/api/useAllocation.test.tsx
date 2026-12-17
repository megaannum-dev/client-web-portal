import { describe, it, expect, vi, beforeEach } from "vitest";
import { renderHook, waitFor, act } from "@testing-library/react";

vi.mock("@/app/(roles)/pm/allocation-matrix/actions", () => ({
  getAllocation: vi.fn(),
  confirmPeriod: vi.fn(),
}));

import {
  getAllocation,
  confirmPeriod as confirmPeriodAction,
} from "@/app/(roles)/pm/allocation-matrix/actions";
import { useAllocation } from "@/hooks/api/useAllocation";
import type { AllocationDTO } from "@/lib/pm/types";

const mockedGetAllocation = vi.mocked(getAllocation);
const mockedConfirmPeriod = vi.mocked(confirmPeriodAction);

function makeDto(overrides: Partial<AllocationDTO> = {}): AllocationDTO {
  return {
    models: [
      {
        id: "m1",
        name: "Alpha",
        model_size: 100000,
        master_ib: "F1111111",
        required_books: ["dt"],
        live: true,
        col_units: 4,
        col_fund: 400000,
      },
    ],
    clients: [{ id: "c1", name: "Alice" }],
    cells: {
      "c1-m1": {
        units: 4,
        fund: 400000,
        accounts: [{ book: "dt", account: "U1111111", capital: 400000 }],
      },
    },
    total_fund: 400000,
    count: 1,
    is_open: false,
    etag: "p1",
    periods: [{ id: "p1", label: "2026-11", status: "confirmed" }],
    open_period_id: null,
    ...overrides,
  };
}

describe("useAllocation", () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it("skips refetch when default route cached a confirmed latest period", async () => {
    const confirmedDto = makeDto();
    mockedGetAllocation.mockResolvedValue({
      result: { success: true, data: confirmedDto },
      etag: "p1",
      notModified: false,
    });

    const { result } = renderHook(() => useAllocation(undefined));

    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.data?.periods[0].label).toBe("2026-11");
    expect(mockedGetAllocation).toHaveBeenCalledTimes(1);

    // Refetch / window focus should hit the confirmed cache guard and skip network.
    act(() => {
      result.current.refetch();
    });
    expect(mockedGetAllocation).toHaveBeenCalledTimes(1);
  });

  it("invalidates cache and reloads confirmed snapshot by label after confirmPeriod", async () => {
    const openDto = makeDto({
      is_open: true,
      etag: "open-etag",
      periods: [{ id: "p2", label: "2026-12", status: "open" }],
      open_period_id: "p2",
    });
    const confirmedDto = makeDto({
      is_open: false,
      etag: "p2",
      periods: [{ id: "p2", label: "2026-12", status: "confirmed" }],
      open_period_id: null,
    });

    mockedGetAllocation
      .mockResolvedValueOnce({
        result: { success: true, data: openDto },
        etag: "open-etag",
        notModified: false,
      })
      .mockResolvedValueOnce({
        result: { success: true, data: confirmedDto },
        etag: "p2",
        notModified: false,
      });

    mockedConfirmPeriod.mockResolvedValue({
      success: true,
      data: { id: "p2", label: "2026-12", status: "confirmed" },
    });

    const { result } = renderHook(() => useAllocation("2026-12"));
    await waitFor(() => expect(result.current.loading).toBe(false));

    await act(async () => {
      const r = await result.current.confirmPeriod("p2", { "c1-m1": { dt: 400000 } });
      expect(r.success).toBe(true);
    });

    expect(mockedConfirmPeriod).toHaveBeenCalledWith("p2", { "c1-m1": { dt: 400000 } });
    expect(mockedGetAllocation).toHaveBeenLastCalledWith("2026-12", undefined);
    expect(result.current.data?.periods[0].status).toBe("confirmed");
  });
});
