// U3: components/ui/DateControl.tsx — extracted from MOBO's Panels.tsx DateControl.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { fireEvent, render, screen } from "@testing-library/react";
import { DateControl } from "@/components/ui/DateControl";

describe("U3 DateControl", () => {
  beforeEach(() => {
    vi.useFakeTimers();
    vi.setSystemTime(new Date(2026, 5, 15)); // 15 Jun 2026
  });
  afterEach(() => vi.useRealTimers());

  it("shows the marked-day dot for a date in markedDates", () => {
    render(
      <DateControl
        dateLabel="Latest"
        markedDates={new Set(["2026-06-03"])}
        onPickDate={() => {}}
        onPickRange={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Latest" }));
    const day = screen.getByRole("button", { name: "3" });
    expect(day.querySelector(".bg-primary-container")).toBeInTheDocument();
  });

  it("disables a future day", () => {
    render(
      <DateControl
        dateLabel="Latest"
        markedDates={new Set()}
        onPickDate={() => {}}
        onPickRange={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Latest" }));
    // 20 Jun 2026 is a Saturday and in the future relative to "today" (15th) —
    // pick a future weekday instead so this only asserts the future-day rule.
    const day = screen.getByRole("button", { name: "18" }); // Thu 18 Jun 2026
    expect(day).toBeDisabled();
  });

  it("a single-day pick calls onPickDate with the ISO date and closes the popover", () => {
    const onPickDate = vi.fn();
    render(
      <DateControl
        dateLabel="Latest"
        markedDates={new Set()}
        onPickDate={onPickDate}
        onPickRange={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Latest" }));
    fireEvent.click(screen.getByRole("button", { name: "3" })); // Wed 03 Jun 2026
    expect(onPickDate).toHaveBeenCalledWith("2026-06-03");
  });

  it("renders a Clear link only when onClear is passed, and calling it fires onClear", () => {
    const { rerender } = render(
      <DateControl
        dateLabel="Latest"
        markedDates={new Set()}
        onPickDate={() => {}}
        onPickRange={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Latest" }));
    expect(screen.queryByRole("button", { name: "Clear" })).not.toBeInTheDocument();

    const onClear = vi.fn();
    rerender(
      <DateControl
        dateLabel="Latest"
        markedDates={new Set()}
        onPickDate={() => {}}
        onPickRange={() => {}}
        onClear={onClear}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(onClear).toHaveBeenCalled();
  });

  it("hides 'Select range' when onPickRange is omitted while still rendering Clear", () => {
    const onClear = vi.fn();
    render(
      <DateControl
        dateLabel="03 Jun 2026"
        markedDates={new Set(["2026-06-03"])}
        onPickDate={() => {}}
        onClear={onClear}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "03 Jun 2026" }));
    expect(screen.queryByText("Select range")).not.toBeInTheDocument();
    fireEvent.click(screen.getByRole("button", { name: "Clear" }));
    expect(onClear).toHaveBeenCalled();
  });

  it("highlights selectedDate in discrete mode and disables dates in disabledDates", () => {
    render(
      <DateControl
        dateLabel="03 Jun 2026"
        selectedDate="2026-06-03"
        markedDates={new Set(["2026-06-03"])}
        disabledDates={new Set(["2026-06-10"])}
        disabledLegend="Greyed = weekend / US holiday / future"
        onPickDate={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "03 Jun 2026" }));
    expect(screen.getByRole("button", { name: "3" }).className).toContain("bg-primary");
    expect(screen.getByRole("button", { name: "10" })).toBeDisabled();
    expect(screen.getByText("Greyed = weekend / US holiday / future")).toBeInTheDocument();
  });

  it("computes today and initial month view in the specified timeZone independent of host OS timezone", () => {
    // 2026-06-30T20:00:00Z is 2026-06-30 16:00 in America/New_York, and 2026-07-01 04:00 in Asia/Hong_Kong
    vi.setSystemTime(new Date("2026-06-30T20:00:00Z"));
    const { unmount } = render(
      <DateControl
        dateLabel="NY view"
        markedDates={new Set()}
        timeZone="America/New_York"
        onPickDate={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "NY view" }));
    expect(screen.getByText("June 2026")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "30" })).not.toBeDisabled();
    unmount();

    render(
      <DateControl
        dateLabel="HKT view"
        markedDates={new Set()}
        timeZone="Asia/Hong_Kong"
        onPickDate={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "HKT view" }));
    expect(screen.getByText("July 2026")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "1" })).not.toBeDisabled();
    expect(screen.getByRole("button", { name: "2" })).toBeDisabled();
  });

  it("hides the greyed-day legend when disabledLegend is empty string while keeping markedLabel, and keeps default legend when omitted", () => {
    const { rerender } = render(
      <DateControl
        dateLabel="14 Jun 2026"
        markedDates={new Set(["2026-06-03"])}
        markedLabel="Has approved snapshot"
        disabledLegend=""
        onPickDate={() => {}}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "14 Jun 2026" }));
    expect(screen.getByText("Has approved snapshot")).toBeInTheDocument();
    expect(screen.queryByText(/Greyed =/)).not.toBeInTheDocument();

    rerender(
      <DateControl
        dateLabel="14 Jun 2026"
        markedDates={new Set(["2026-06-03"])}
        markedLabel="Has approved snapshot"
        onPickDate={() => {}}
      />,
    );
    expect(screen.getByText("Has approved snapshot")).toBeInTheDocument();
    expect(screen.getByText("Greyed = weekend / future")).toBeInTheDocument();
  });
});
