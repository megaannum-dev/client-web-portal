"use client";

// MegaCRM — PM · Allocation Report. Review the day's draft, approve + sign it, browse historical snapshots.
// All business logic (draft, checks, signing) is backend; this page only renders and posts the digest.
import { useMemo, useState } from "react";
import { toast } from "sonner";
import { CalendarClock, Check, History, TriangleAlert } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Chip } from "@/components/ui/Chip";
import { DateControl } from "@/components/ui/DateControl";
import { PageHeader } from "@/components/ui/PageHeader";
import { Modal } from "@/components/pm/Shared";
import { PcStatusWidget } from "@/components/pm/allocation-report/PcStatusWidget";
import { useAllocationReport } from "@/hooks/api/useAllocationReport";
import { useCanEdit } from "@/hooks/usePageAccess";
import type { ReportContent, ReportIssue } from "@/lib/pm/allocationReport";
import AllocationReportSkeleton from "./Skeleton";

const usd = (n: number) =>
  n.toLocaleString("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 0,
  });
const TH =
  "px-4 py-3 text-left text-[12px] font-semibold uppercase tracking-wide text-secondary";
const TD = "px-4 py-3 text-[13.5px] text-on-surface";

/** Bare ISO date ("YYYY-MM-DD") formatted in UTC so negative-UTC locales never shift a day backward. */
function fmtDayLabel(day: string | null): string {
  if (!day) return "—";
  const d = new Date(day);
  if (Number.isNaN(d.getTime())) return day;
  return d.toLocaleDateString("en-GB", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  });
}

function IssueList({
  title,
  items,
  error,
}: {
  title: string;
  items: ReportIssue[];
  error: boolean;
}) {
  if (items.length === 0) return null;
  return (
    <div
      className="rounded-md border px-4 py-3"
      style={
        error
          ? { background: "#ffebee", borderColor: "#ffcdd2", color: "#93000a" }
          : { background: "#fff6e6", borderColor: "#ffe2b0", color: "#9a5b00" }
      }
    >
      <div className="flex items-center gap-2 text-[13.5px] font-bold">
        <TriangleAlert size={15} strokeWidth={2} /> {title} ({items.length})
      </div>
      <ul className="mt-1.5 list-disc pl-6 text-[12.5px] leading-[1.6]">
        {items.map((i, k) => (
          <li key={k}>
            <span className="font-mono">{i.path}</span> — {i.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

function ReportBody({ content }: { content: ReportContent }) {
  return (
    <>
      <div className="grid grid-cols-2 gap-3.5 md:grid-cols-4">
        {content.models.map((m) => (
          <div
            key={m.model_code}
            className="rounded-[14px] border border-outline-variant bg-surface-lowest px-4 py-3.5 shadow-card"
          >
            <div className="text-[12px] font-semibold text-secondary">
              {m.model_code}
            </div>
            <div className="mt-1 text-[20px] font-semibold text-on-surface">
              {usd(m.capital_total_usd)}
            </div>
            <div className="text-[12px] text-secondary">
              {m.account_count} accounts
            </div>
          </div>
        ))}
      </div>
      <Card title={`Accounts (${content.accounts.length})`} pad={false}>
        <div className="overflow-x-auto">
          <table className="w-full">
            <thead className="bg-surface-low">
              <tr>
                {[
                  "Account",
                  "Client ref",
                  "Model",
                  "Status",
                  "Change",
                  "Capital",
                  "Value at IB",
                  "Cash date",
                  "Mandate",
                  "Permissions",
                ].map((h) => (
                  <th key={h} className={TH}>
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {content.accounts.map((a) => (
                <tr
                  key={`${a.ib_account}|${a.model_code}`}
                  className="border-t border-outline-variant"
                >
                  <td className={`${TD} font-mono`}>{a.ib_account}</td>
                  <td className={TD}>{a.client_ref}</td>
                  <td className={TD}>{a.model_code}</td>
                  <td className={TD}>{a.status}</td>
                  <td className={TD}>{a.change}</td>
                  <td className={TD}>{usd(a.capital_usd)}</td>
                  <td className={TD}>{usd(a.account_value_usd)}</td>
                  <td className={TD}>{a.cash_date ?? "—"}</td>
                  <td className={TD}>
                    {a.mandate_ok ? (
                      <Chip tone="active">OK</Chip>
                    ) : (
                      <Chip tone="failed">Missing</Chip>
                    )}
                  </td>
                  <td className={TD}>{a.permissions.join(", ") || "—"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </Card>
    </>
  );
}

export default function AllocationReportPage() {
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
  } = useAllocationReport();
  const canEdit = useCanEdit("pm.allocation-report");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);

  const markedDates = useMemo(
    () => new Set(history?.activityDays ?? draft?.activityDays ?? []),
    [history?.activityDays, draft?.activityDays],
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
          onClick={() => void reload()}
        >
          Retry
        </Button>
      </div>
    );

  const isHistorical = pickedDay !== null;
  const isNonTradingFallback = !isHistorical && Boolean(draft.nonTradingDay);
  const blocked =
    draft.errors.length > 0 ||
    draft.activityMissing ||
    !draft.draftDigest ||
    isNonTradingFallback;

  const subtitle = isHistorical
    ? `Historical snapshot · IB activity ${pickedDay} · trade date ${history?.snapshot?.tradeDate ?? history?.tradeDate ?? "—"}`
    : isNonTradingFallback
      ? `No report scheduled for ${draft.nonTradingDay} · US market closed`
      : `Trade date ${draft.tradeDate ?? "—"} · built from IB activity of ${draft.sourceDay ?? "—"} · due ${draft.deadlineHkt} HKT`;

  const submit = async () => {
    setBusy(true);
    const r = await approve();
    setBusy(false);
    if (r.success) {
      setConfirming(false);
      toast.success("Allocation report approved and signed.");
      return;
    }
    setConfirming(false);
    if (r.code === "HTTP_409")
      toast.error(
        "The draft changed (or another report was just approved). Reload and review again.",
      );
    else toast.error(r.error ?? "Approval failed.");
    void reload();
  };

  return (
    <div className="relative -mx-16 -my-8 min-h-[calc(100vh_-_64px)]">
      <div className="flex flex-col gap-4 px-16 py-8">
        <PageHeader
          title="Daily Portfolio Report"
          subtitle={subtitle}
          actions={
            <>
              <DateControl
                dateLabel={isHistorical ? fmtDayLabel(pickedDay) : "Current draft"}
                selectedDate={pickedDay ?? undefined}
                markedDates={markedDates}
                markedLabel="Has IB activity"
                disabledDates={usHolidays}
                disabledLegend="Greyed = weekend / US holiday / future"
                timeZone="Asia/Hong_Kong"
                onPickDate={setPickedDay}
                onClear={isHistorical ? () => setPickedDay(null) : undefined}
              />
              {!isHistorical && !isNonTradingFallback && canEdit && (
                <Button
                  icon={Check}
                  disabled={blocked || busy}
                  onClick={() => setConfirming(true)}
                >
                  Approve &amp; sign
                </Button>
              )}
            </>
          }
        />

        {isHistorical ? (
          <>
            <div className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-outline-variant bg-surface-low px-4 py-3">
              <div className="flex items-center gap-2.5 text-[13.5px]">
                <History size={17} strokeWidth={2} className="shrink-0 text-secondary" />
                <div>
                  <span className="font-bold text-on-surface">
                    Historical view · IB activity {fmtDayLabel(pickedDay)}
                  </span>
                  <span className="ml-2 text-secondary">Read-only snapshot</span>
                </div>
              </div>
              <Button variant="secondary" onClick={() => setPickedDay(null)}>
                Back to current draft
              </Button>
            </div>

            {historyError ? (
              <div className="rounded-md border border-outline-variant bg-surface-lowest px-4 py-3 text-[13.5px] text-error">
                {historyError}
              </div>
            ) : historyLoading ? (
              <div className="rounded-2xl border border-outline-variant bg-surface-lowest px-6 py-10 text-center text-[13.5px] text-secondary shadow-card">
                Loading snapshot for {fmtDayLabel(pickedDay)}…
              </div>
            ) : !history?.snapshot ? (
              <div className="flex flex-col items-center gap-2.5 rounded-2xl border border-outline-variant bg-surface-lowest px-8 py-12 text-center shadow-card">
                <span className="flex h-12 w-12 items-center justify-center rounded-[14px] bg-surface-low text-secondary">
                  <History size={22} strokeWidth={1.75} />
                </span>
                <div className="text-[16px] font-bold text-on-surface">
                  No approved snapshot for {fmtDayLabel(pickedDay)}
                </div>
                <p className="max-w-[420px] text-[13.5px] leading-[1.55] text-secondary">
                  No allocation report was approved and signed for IB activity date {pickedDay}
                  {history?.tradeDate ? ` (trade date ${history.tradeDate})` : ""}.
                </p>
              </div>
            ) : (
              <>
                <PcStatusWidget snapshot={history.snapshot} />
                <ReportBody content={history.snapshot.content} />
              </>
            )}
          </>
        ) : isNonTradingFallback ? (
          <div className="flex flex-col items-center gap-3 rounded-2xl border border-outline-variant bg-surface-lowest px-8 py-14 text-center shadow-card">
            <span className="flex h-14 w-14 items-center justify-center rounded-[14px] bg-primary-fixed text-primary">
              <CalendarClock size={26} strokeWidth={1.75} />
            </span>
            <div className="text-[17px] font-bold text-on-surface">
              No allocation report due for {fmtDayLabel(draft.nonTradingDay)}
            </div>
            <p className="max-w-[460px] text-[13.5px] leading-[1.55] text-secondary">
              US markets are closed on weekends and US market holidays, so no draft is opened and
              nothing is sent to Portfolio Commander today. Use the calendar above to browse
              historical snapshots.
            </p>
          </div>
        ) : (
          <>
            {draft.latestSnapshot && <PcStatusWidget snapshot={draft.latestSnapshot} />}
            {draft.activityMissing && (
              <div className="rounded-md border border-outline-variant bg-surface-low px-4 py-3 text-[13.5px] text-secondary">
                IB activity statement for {draft.sourceDay} not archived yet — it is
                retried at the next scheduled fetch
              </div>
            )}
            <IssueList
              title="Errors — approval is blocked"
              items={draft.errors}
              error
            />
            <IssueList title="Warnings" items={draft.warnings} error={false} />
            {draft.content && <ReportBody content={draft.content} />}
          </>
        )}

        {!isHistorical && !isNonTradingFallback && canEdit && confirming && (
          <Modal
            title={`Approve & sign the ${draft.tradeDate} report?`}
            subtitle="The report is signed and sent to PC. It cannot be edited afterwards."
            onClose={() => {
              if (!busy) setConfirming(false);
            }}
            width={470}
            centered
            footer={
              <>
                <Button
                  variant="secondary"
                  className="ml-auto"
                  disabled={busy}
                  onClick={() => setConfirming(false)}
                >
                  Cancel
                </Button>
                <Button
                  icon={Check}
                  disabled={busy}
                  onClick={() => void submit()}
                >
                  {busy ? "Signing…" : "Approve & sign"}
                </Button>
              </>
            }
          >
            <div className="text-[13.5px] leading-[1.6] text-secondary">
              <b className="text-on-surface">
                {draft.content?.accounts.length ?? 0} accounts
              </b>{" "}
              across {draft.content?.models.length ?? 0} models
              {draft.warnings.length > 0 && (
                <> with {draft.warnings.length} warning(s)</>
              )}
              .
            </div>
          </Modal>
        )}
      </div>
    </div>
  );
}
