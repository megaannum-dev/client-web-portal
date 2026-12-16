"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { toast } from "sonner";
import {
  ArrowLeft,
  CalendarClock,
  Check,
  ChevronLeft,
  ChevronRight,
  Clock,
  FileText,
  History,
  X,
} from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Chip } from "@/components/ui/Chip";
import { DateControl } from "@/components/ui/DateControl";
import { PageHeader } from "@/components/ui/PageHeader";
import { Modal } from "@/components/pm/Shared";
import {
  PcStatusTag,
  ValidationIconButton,
  ValidationWarningsBox,
} from "@/components/pm/allocation-report/PcStatusWidget";
import { useAllocationReport } from "@/hooks/api/useAllocationReport";
import { useCanEdit } from "@/hooks/usePageAccess";
import type {
  DraftSchemaWarning,
  ReportDraft,
  SnapshotView,
} from "@/lib/pm/allocationReport";
import AllocationReportSkeleton from "@/app/(roles)/pm/allocation-report/Skeleton";

export interface AllocationReportClientProps {
  initialDraft: ReportDraft | null;
  initialError: string | null;
}

const usd = (n: number) =>
  n.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  });

const TH_BASE =
  "whitespace-nowrap px-[18px] py-[11px] text-[11.5px] font-bold uppercase tracking-[0.05em] text-secondary";
const TD_BASE = "whitespace-nowrap px-[18px] py-[13px] text-on-surface";

/** Bare ISO date ("YYYY-MM-DD") formatted in UTC so negative-UTC locales never shift a day backward. */
function fmtDayLabel(day: string | null): string {
  if (!day) return "—";
  const normalized = /^\d{4}-\d{2}-\d{2}$/.test(day) ? `${day}T00:00:00Z` : day;
  const d = new Date(normalized);
  if (Number.isNaN(d.getTime())) return day;
  return d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

function fmtApprovedTime(asOf: string | undefined): string {
  if (!asOf) return "—";
  const d = new Date(asOf);
  if (Number.isNaN(d.getTime())) return "—";
  return `${d.toLocaleTimeString("en-US", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Asia/Hong_Kong",
  })} HKT`;
}

function MetaDivider() {
  return (
    <span className="h-3.5 w-px bg-outline-variant" aria-hidden="true" />
  );
}

function buildProblemCellMap(
  warnings: DraftSchemaWarning[] | undefined,
): Map<string, string> {
  const map = new Map<string, string>();
  if (!warnings) return map;
  for (const w of warnings) {
    if (w.accountIndex !== undefined && w.field) {
      const key = `${w.accountIndex}:${w.field}`;
      const existing = map.get(key);
      map.set(key, existing ? `${existing}; ${w.message}` : w.message);
    }
  }
  return map;
}

const PROBLEM_CELL_CLASS =
  "bg-primary-fixed ring-1 ring-inset ring-primary-fixed-dim";

function ReportBody({
  snapshot,
  selectedModel,
  onToggleModel,
  onClearModel,
}: {
  snapshot: SnapshotView;
  selectedModel: string | null;
  onToggleModel: (modelCode: string) => void;
  onClearModel: () => void;
}) {
  const totalCapital = snapshot.models.reduce(
    (sum, m) => sum + m.capital_total_usd,
    0,
  );
  const indexedAccounts = snapshot.accounts.map((account, accountIndex) => ({
    account,
    accountIndex,
  }));
  const filteredAccounts = selectedModel
    ? indexedAccounts.filter((item) => item.account.model_code === selectedModel)
    : indexedAccounts;
  const problemMap = buildProblemCellMap(snapshot.schemaWarnings);

  return (
    <>
      <div className="bg-surface-lowest px-6 pb-5 pt-6">
        <div className="mb-3.5 flex flex-wrap items-center justify-between gap-3">
          <span className="text-label-md uppercase text-secondary">
            Model Allocation
          </span>
          <span className="text-[13px] text-secondary tabular-nums">
            Total capital{" "}
            <strong className="font-bold text-on-surface">
              {usd(totalCapital)}
            </strong>{" "}
            · {snapshot.accounts.length}{" "}
            {snapshot.accounts.length === 1 ? "account" : "accounts"}
          </span>
        </div>

        <div className="grid grid-cols-1 gap-3.5 sm:grid-cols-2 lg:grid-cols-4">
          {snapshot.models.map((m, idx) => {
            const share =
              totalCapital > 0
                ? Math.round((m.capital_total_usd / totalCapital) * 100)
                : 0;
            const isSelected = selectedModel === m.model_code;
            return (
              <button
                key={`${m.model_code}-${idx}`}
                type="button"
                aria-pressed={isSelected}
                onClick={() => onToggleModel(m.model_code)}
                className={[
                  "flex cursor-pointer flex-col gap-1.5 rounded-md border px-[18px] py-4 text-left transition-all duration-150",
                  "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30",
                  isSelected
                    ? "border-primary bg-surface-lowest shadow-hover ring-1 ring-primary"
                    : "border-outline-variant bg-surface hover:border-outline hover:bg-surface-lowest hover:shadow-hover",
                ].join(" ")}
              >
                <div className="flex w-full items-center justify-between gap-2">
                  <span
                    className={[
                      "text-[12px] font-bold uppercase tracking-[0.05em]",
                      isSelected ? "text-primary" : "text-secondary",
                    ].join(" ")}
                  >
                    {m.model_code}
                  </span>
                  <span className="rounded-full bg-surface-container px-2 py-[1px] text-[11.5px] font-semibold text-secondary tabular-nums">
                    {share}%
                  </span>
                </div>
                <div className="text-[26px] font-bold leading-8 tracking-[-0.01em] text-on-surface tabular-nums">
                  {usd(m.capital_total_usd)}
                </div>
                <div className="text-[13px] text-secondary tabular-nums">
                  {m.account_count}{" "}
                  {m.account_count === 1 ? "account" : "accounts"}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      <div className="border-t border-outline-variant">
        <div className="flex flex-wrap items-center justify-between gap-3 px-6 py-4">
          <h2 className="text-[18px] font-semibold leading-6 text-on-surface tabular-nums">
            Accounts ({filteredAccounts.length})
          </h2>
          {selectedModel ? (
            <button
              type="button"
              onClick={onClearModel}
              className="inline-flex cursor-pointer items-center gap-1.5 rounded-full bg-primary-fixed px-2.5 py-1 text-[12px] font-semibold text-primary-on-fixed-variant transition-opacity hover:opacity-85"
            >
              <span>Model: {selectedModel}</span>
              <X size={13} strokeWidth={2} />
            </button>
          ) : (
            <span className="text-[12.5px] text-secondary">
              Click a model card above to filter
            </span>
          )}
        </div>

        <div className="overflow-x-auto">
          <table className="w-full border-collapse text-[14px]">
            <thead>
              <tr className="border-t border-outline-variant bg-surface-low">
                <th className={`${TH_BASE} text-left`}>Account</th>
                <th className={`${TH_BASE} text-left`}>Client ref</th>
                <th className={`${TH_BASE} text-left`}>Model</th>
                <th className={`${TH_BASE} text-left`}>Status</th>
                <th className={`${TH_BASE} text-left`}>Change</th>
                <th className={`${TH_BASE} text-right`}>Capital</th>
                <th className={`${TH_BASE} text-right`}>Value at IB</th>
                <th className={`${TH_BASE} text-left`}>Cash date</th>
                <th className={`${TH_BASE} text-left`}>Mandate</th>
                <th className={`${TH_BASE} text-left`}>Permissions</th>
              </tr>
            </thead>
            <tbody>
              {filteredAccounts.map(({ account: a, accountIndex }) => {
                const cellProps = (field: string, extra = "") => {
                  const problem = problemMap.get(`${accountIndex}:${field}`);
                  return {
                    className: [TD_BASE, extra, problem ? PROBLEM_CELL_CLASS : ""]
                      .filter(Boolean)
                      .join(" "),
                    title: problem,
                  };
                };
                return (
                  <tr
                    key={`${a.ib_account}|${a.model_code}|${accountIndex}`}
                    className="border-t border-outline-variant transition-colors hover:bg-surface-container"
                  >
                    <td {...cellProps("ib_account", "font-mono font-semibold")}>
                      {a.ib_account}
                    </td>
                    <td {...cellProps("client_ref")}>{a.client_ref}</td>
                    <td {...cellProps("model_code", "font-semibold")}>
                      {a.model_code}
                    </td>
                    <td {...cellProps("status", "text-secondary")}>
                      {a.status}
                    </td>
                    <td {...cellProps("change", "text-secondary")}>
                      {a.change}
                    </td>
                    <td
                      {...cellProps(
                        "capital_usd",
                        "text-right font-semibold tabular-nums",
                      )}
                    >
                      {usd(a.capital_usd)}
                    </td>
                    <td
                      {...cellProps(
                        "account_value_usd",
                        "text-right tabular-nums",
                      )}
                    >
                      {usd(a.account_value_usd)}
                    </td>
                    <td {...cellProps("cash_date", "text-secondary tabular-nums")}>
                      {a.cash_date ?? "—"}
                    </td>
                    <td {...cellProps("mandate_ok")}>
                      {a.mandate_ok ? (
                        <Chip tone="active">OK</Chip>
                      ) : (
                        <Chip tone="failed">Missing</Chip>
                      )}
                    </td>
                    <td {...cellProps("permissions", "text-secondary")}>
                      {a.permissions.join(", ") || "—"}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </>
  );
}

export function AllocationReportClient({
  initialDraft,
  initialError,
}: AllocationReportClientProps) {
  const router = useRouter();
  const {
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
  } = useAllocationReport({ draft: initialDraft, error: initialError });
  const canEdit = useCanEdit("pm.allocation-report");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [selectedHistIdx, setSelectedHistIdx] = useState(0);
  const [selectedModel, setSelectedModel] = useState<string | null>(null);

  useEffect(() => {
    setSelectedHistIdx(0);
    setSelectedModel(null);
  }, [pickedDay]);

  const handlePickDay = (day: string | null) => {
    setSelectedHistIdx(0);
    setSelectedModel(null);
    setPickedDay(day);
  };

  const handleToggleModel = (modelCode: string) => {
    setSelectedModel((prev) => (prev === modelCode ? null : modelCode));
  };

  const markedDates = useMemo(
    () => new Set(draft?.snapshotTradeDates ?? []),
    [draft?.snapshotTradeDates],
  );
  const usHolidays = useMemo(
    () => new Set(draft?.usHolidays ?? []),
    [draft?.usHolidays],
  );

  if (loading && !draft) return <AllocationReportSkeleton />;
  if (!draft)
    return (
      <div className="px-16 py-8">
        <h1 className="text-[28px] font-semibold tracking-[-0.01em] text-on-surface">
          Daily Portfolio Report
        </h1>
        <p className="mt-4 text-[14px] text-secondary">
          {error ?? "Could not load the draft."}
        </p>
        <Button
          className="mt-4"
          variant="secondary"
          onClick={() => {
            void reload();
            router.refresh();
          }}
        >
          Retry
        </Button>
      </div>
    );

  const isHistorical = pickedDay !== null;
  const isNonTradingFallback = !isHistorical && Boolean(draft.nonTradingDay);
  const draftOpenHkt = draft.draftOpenHkt ?? "17:00";
  const isWaitingForDraft =
    !isHistorical &&
    !isNonTradingFallback &&
    (draft.activityMissing || !draft.draft);
  const blocked =
    draft.activityMissing || !draft.draft || isNonTradingFallback;

  const subtitle = isHistorical
    ? "Historical Snapshots · Read Only"
    : isNonTradingFallback
      ? `No report scheduled for ${draft.nonTradingDay} · US market closed`
      : isWaitingForDraft
        ? `Waiting for draft opening at ${draftOpenHkt} HKT`
        : "Current Draft · Open for Review";

  const submit = async () => {
    setBusy(true);
    const r = await approve();
    setBusy(false);
    if (r.success) {
      setConfirming(false);
      toast.success("Allocation report approved and signed.");
      router.refresh();
      return;
    }
    setConfirming(false);
    toast.error(
      r.error ||
        (r.code === "HTTP_409"
          ? "Approval conflict. Reload and review again."
          : "Approval failed."),
    );
    void reload();
    router.refresh();
  };

  const activeHistoricalSnapshot =
    history && history.snapshots.length > 0
      ? (history.snapshots[selectedHistIdx] ?? history.snapshots[0])
      : null;

  const draftWarnings = draft.draft?.schemaWarnings ?? [];
  const draftWarningsCount = draftWarnings.length;

  return (
    <div className="relative -mx-16 -my-8 min-h-[calc(100vh_-_64px)]">
      <div className="px-16 py-8">
        <PageHeader
          title="Daily Portfolio Report"
          subtitle={subtitle}
          actions={
            <>
              <DateControl
                dateLabel={isHistorical ? fmtDayLabel(pickedDay) : "Current draft"}
                selectedDate={pickedDay ?? undefined}
                markedDates={markedDates}
                markedLabel="Has approved snapshot"
                disabledDates={usHolidays}
                disabledLegend=""
                timeZone="Asia/Hong_Kong"
                onPickDate={handlePickDay}
              />
              {isHistorical ? (
                <Button icon={ArrowLeft} onClick={() => handlePickDay(null)}>
                  Back to current draft
                </Button>
              ) : (
                !isNonTradingFallback &&
                canEdit && (
                  <Button
                    icon={Check}
                    disabled={blocked || busy}
                    onClick={() => setConfirming(true)}
                  >
                    Approve &amp; sign
                  </Button>
                )
              )}
            </>
          }
        />

        <section className="overflow-hidden rounded-2xl border border-outline-variant bg-surface-lowest shadow-card">
          {isHistorical ? (
            historyError ? (
              <>
                <div className="border-b border-outline-variant bg-surface-low px-6 py-4">
                  <div className="flex items-center gap-2 text-[12px] font-bold text-on-surface">
                    <History size={16} strokeWidth={1.75} className="shrink-0" />
                    <span>
                      Historical view · Targeting Trade date{" "}
                      <span className="tabular-nums">{pickedDay}</span>
                    </span>
                  </div>
                </div>
                <div className="px-6 py-10 text-center text-[13.5px] text-error">
                  {historyError}
                </div>
              </>
            ) : historyLoading ? (
              <div className="px-6 py-14 text-center text-[13.5px] text-secondary">
                Loading snapshot for {fmtDayLabel(pickedDay)}…
              </div>
            ) : !history || history.snapshots.length === 0 || !activeHistoricalSnapshot ? (
              <>
                <div className="border-b border-outline-variant bg-surface-low px-6 py-4">
                  <div className="flex flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[12px] font-bold text-on-surface">
                      <History size={16} strokeWidth={1.75} className="shrink-0" />
                      <span>
                        Historical view · IB Activity Report{" "}
                        <span className="tabular-nums">
                          {history?.sourceDay ?? "—"}
                        </span>
                      </span>
                    </div>
                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1 text-[13px] text-secondary">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Targeting Trade date:
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          {pickedDay}
                        </span>
                      </span>
                    </div>
                  </div>
                </div>
                <div className="flex flex-col items-center justify-center gap-3 px-8 py-16 text-center">
                  <span className="mb-1 flex h-[52px] w-[52px] items-center justify-center rounded-[14px] bg-surface-low text-secondary">
                    <History size={24} strokeWidth={1.75} />
                  </span>
                  <div className="text-[18px] font-bold text-on-surface">
                    No portfolio report for {fmtDayLabel(pickedDay)}
                  </div>
                  <p className="max-w-[460px] text-[14px] leading-[21px] text-secondary">
                    No portfolio report was prepared for trade date {pickedDay}
                  </p>
                </div>
              </>
            ) : (
              <>
                <div className="flex flex-wrap items-start justify-between gap-5 border-b border-outline-variant bg-surface-low px-6 py-4">
                  <div className="flex min-w-0 flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[12px] font-bold text-on-surface">
                      <History size={16} strokeWidth={1.75} className="shrink-0" />
                      <span>
                        Historical view · IB Activity Report{" "}
                        <span className="tabular-nums">
                          {history.sourceDay ?? "—"}
                        </span>{" "}
                        · Report ID{" "}
                        <span className="font-mono">
                          {activeHistoricalSnapshot.report_id
                            ? activeHistoricalSnapshot.report_id.slice(-8)
                            : "—"}
                        </span>
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px] text-secondary">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Sequence Number:
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          #{activeHistoricalSnapshot.sequence}
                        </span>
                      </span>
                      <MetaDivider />
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Approved by
                        </span>
                        <span className="font-semibold text-on-surface">
                          {activeHistoricalSnapshot.approved_by_name ??
                            activeHistoricalSnapshot.approved_by ??
                            "—"}
                        </span>
                      </span>
                      <MetaDivider />
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Approved at
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          {fmtApprovedTime(activeHistoricalSnapshot.as_of)}
                        </span>
                      </span>
                      <MetaDivider />
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Targeting Trade date:
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          {activeHistoricalSnapshot.trade_date}
                        </span>
                      </span>
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-2.5">
                    <ValidationIconButton
                      warnings={activeHistoricalSnapshot.schemaWarnings ?? []}
                      subtitle={`Snapshot #${activeHistoricalSnapshot.sequence} · Trade date ${activeHistoricalSnapshot.trade_date}`}
                    />
                    <PcStatusTag snapshot={activeHistoricalSnapshot} />
                  </div>
                </div>

                <ReportBody
                  snapshot={activeHistoricalSnapshot}
                  selectedModel={selectedModel}
                  onToggleModel={handleToggleModel}
                  onClearModel={() => setSelectedModel(null)}
                />

                {history.snapshots.length > 1 && (
                  <div className="flex flex-wrap items-center justify-between gap-4 border-t border-outline-variant bg-surface-low px-6 py-3">
                    <span className="text-[13px] text-secondary">
                      Showing{" "}
                      <strong className="font-semibold text-on-surface tabular-nums">
                        {selectedHistIdx + 1}
                      </strong>{" "}
                      of{" "}
                      <strong className="font-semibold text-on-surface tabular-nums">
                        {history.snapshots.length}
                      </strong>{" "}
                      approved snapshots for trade date{" "}
                      <strong className="font-semibold text-on-surface tabular-nums">
                        {pickedDay}
                      </strong>
                    </span>

                    <div
                      role="group"
                      aria-label="Snapshot pagination"
                      className="inline-flex items-center gap-1 rounded border border-outline-variant bg-surface-lowest p-0.5"
                    >
                      <button
                        type="button"
                        aria-label="Previous snapshot"
                        title="Previous snapshot"
                        disabled={selectedHistIdx === 0}
                        onClick={() => {
                          setSelectedHistIdx((i) => Math.max(0, i - 1));
                          setSelectedModel(null);
                        }}
                        className="inline-flex h-[26px] w-[26px] cursor-pointer items-center justify-center rounded-[6px] text-secondary transition-colors hover:bg-surface-container hover:text-on-surface disabled:cursor-not-allowed disabled:opacity-35"
                      >
                        <ChevronLeft size={15} strokeWidth={2} />
                      </button>

                      <div className="inline-flex items-center gap-0.5 px-0.5">
                        {history.snapshots.map((s, idx) => {
                          const isCurrent = idx === selectedHistIdx;
                          return (
                            <button
                              key={
                                s.report_id ??
                                `${s.trade_date}-${s.sequence}-${idx}`
                              }
                              type="button"
                              aria-current={isCurrent ? "page" : undefined}
                              onClick={() => {
                                setSelectedHistIdx(idx);
                                setSelectedModel(null);
                              }}
                              className={[
                                "h-[26px] cursor-pointer rounded-[6px] px-[9px] text-[12px] font-semibold tabular-nums transition-colors",
                                isCurrent
                                  ? "bg-primary text-primary-foreground"
                                  : "bg-transparent text-secondary hover:bg-surface-container hover:text-on-surface",
                              ].join(" ")}
                            >
                              {idx + 1}
                            </button>
                          );
                        })}
                      </div>

                      <button
                        type="button"
                        aria-label="Next snapshot"
                        title="Next snapshot"
                        disabled={
                          selectedHistIdx === history.snapshots.length - 1
                        }
                        onClick={() => {
                          setSelectedHistIdx((i) =>
                            Math.min(history.snapshots.length - 1, i + 1),
                          );
                          setSelectedModel(null);
                        }}
                        className="inline-flex h-[26px] w-[26px] cursor-pointer items-center justify-center rounded-[6px] text-secondary transition-colors hover:bg-surface-container hover:text-on-surface disabled:cursor-not-allowed disabled:opacity-35"
                      >
                        <ChevronRight size={15} strokeWidth={2} />
                      </button>

                      <span className="whitespace-nowrap px-1.5 text-[12px] text-secondary tabular-nums">
                        {selectedHistIdx + 1} / {history.snapshots.length}
                      </span>
                    </div>
                  </div>
                )}
              </>
            )
          ) : isNonTradingFallback ? (
            <div className="flex flex-col items-center justify-center gap-3 px-8 py-16 text-center">
              <span className="mb-1 flex h-[52px] w-[52px] items-center justify-center rounded-[14px] bg-primary-fixed text-primary">
                <CalendarClock size={24} strokeWidth={1.75} />
              </span>
              <div className="text-[18px] font-bold text-on-surface">
                No allocation report due for {fmtDayLabel(draft.nonTradingDay)}
              </div>
              <p className="max-w-[460px] text-[14px] leading-[21px] text-secondary">
                US markets are closed on weekends and US market holidays, so no
                draft is opened and nothing is sent to Portfolio Commander
                today. Use the calendar above to browse historical snapshots.
              </p>
            </div>
          ) : isWaitingForDraft ? (
            <div className="flex flex-col items-center justify-center gap-3 px-8 py-16 text-center">
              <span className="mb-1 flex h-[52px] w-[52px] items-center justify-center rounded-[14px] bg-primary-fixed text-primary">
                <Clock size={24} strokeWidth={1.75} />
              </span>
              <div className="text-[18px] font-bold text-on-surface">
                Waiting for draft opening at {draftOpenHkt} HKT
              </div>
              <p className="max-w-[460px] text-[14px] leading-[21px] text-secondary">
                The daily portfolio draft will open at {draftOpenHkt} HKT once
                the IB activity statement is archived. Use the calendar above to
                browse approved historical snapshots.
              </p>
            </div>
          ) : (
            draft.draft && (
              <>
                <div className="flex flex-wrap items-start justify-between gap-5 border-b border-outline-variant bg-surface-low px-6 py-4">
                  <div className="flex min-w-0 flex-col gap-2">
                    <div className="flex flex-wrap items-center gap-2 text-[12px] font-bold text-on-surface">
                      <FileText
                        size={16}
                        strokeWidth={1.75}
                        className="shrink-0"
                      />
                      <span>
                        Current draft · IB Activity Report{" "}
                        <span className="tabular-nums">
                          {draft.sourceDay ?? "—"}
                        </span>
                      </span>
                    </div>

                    <div className="flex flex-wrap items-center gap-x-4 gap-y-1.5 text-[13px] text-secondary">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Next sequence
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          #{draft.draft.sequence}
                        </span>
                      </span>
                      <MetaDivider />
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Expected Approval by:
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          {draft.deadlineHkt} HKT
                        </span>
                      </span>
                      <MetaDivider />
                      <span className="inline-flex items-center gap-1.5">
                        <span className="text-[11px] font-semibold uppercase tracking-[0.05em] text-secondary">
                          Targeting Trade date:
                        </span>
                        <span className="font-semibold text-on-surface tabular-nums">
                          {draft.draft.trade_date}
                        </span>
                      </span>
                    </div>
                  </div>

                  <div className="flex shrink-0 items-center gap-2.5">
                    <ValidationIconButton
                      warnings={draft.draft.schemaWarnings ?? []}
                      subtitle={`Current draft · Trade date ${draft.draft.trade_date}`}
                    />
                    <div
                      role="status"
                      aria-label="Draft status: Open for review"
                      className="inline-flex h-10 items-center gap-2.5 rounded border border-primary-fixed-dim bg-primary-fixed px-3.5 text-left text-primary-on-fixed-variant"
                    >
                      <span className="h-2 w-2 shrink-0 rounded-full bg-primary" />
                      <span className="flex flex-col leading-[1.15]">
                        <span className="text-[10px] font-bold uppercase tracking-[0.06em] opacity-80">
                          Draft Status
                        </span>
                        <span className="whitespace-nowrap text-[13.5px] font-bold">
                          Open for review
                        </span>
                      </span>
                    </div>
                  </div>
                </div>

                <ReportBody
                  snapshot={draft.draft}
                  selectedModel={selectedModel}
                  onToggleModel={handleToggleModel}
                  onClearModel={() => setSelectedModel(null)}
                />
              </>
            )
          )}
        </section>

        {!isHistorical && !isNonTradingFallback && canEdit && confirming && (
          <Modal
            title={`Approve & sign the ${draft.draft?.trade_date} report?`}
            subtitle="A signed report cannot be changed; a trade date still accepts further snapshots while open."
            onClose={() => {
              if (!busy) setConfirming(false);
            }}
            width={draftWarningsCount > 0 ? 540 : 470}
            centered
            footer={
              <>
                <Button
                  variant="secondary"
                  className="ml-auto"
                  disabled={busy}
                  onClick={() => setConfirming(false)}
                >
                  {draftWarningsCount > 0 ? "Go back & fix" : "Cancel"}
                </Button>
                <Button
                  icon={Check}
                  disabled={busy}
                  onClick={() => void submit()}
                >
                  {busy
                    ? "Signing…"
                    : draftWarningsCount > 0
                      ? "Approve anyway"
                      : "Approve & sign"}
                </Button>
              </>
            }
          >
            <div className="flex flex-col gap-3.5">
              <div className="text-[13.5px] leading-[1.6] text-secondary">
                <b className="text-on-surface">
                  {draft.draft?.accounts.length ?? 0} accounts
                </b>{" "}
                across {draft.draft?.models.length ?? 0} models.
              </div>
              {draftWarningsCount > 0 && (
                <ValidationWarningsBox
                  warnings={draftWarnings}
                  title={`${draftWarningsCount} validation ${draftWarningsCount === 1 ? "issue" : "issues"} detected`}
                  intro="We recommend going back to fix the highlighted cells before approving & signing this report."
                />
              )}
            </div>
          </Modal>
        )}
      </div>
    </div>
  );
}
