"use client";

// MegaCRM — PM · Allocation Report. Review the day's draft, approve + sign it, read the history.
// All business logic (draft, checks, signing) is backend; this page only renders and posts the digest.
import { Fragment, useState } from "react";
import { toast } from "sonner";
import { Check, Eye, TriangleAlert } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Card } from "@/components/ui/Card";
import { Chip, type ChipTone } from "@/components/ui/Chip";
import { Modal } from "@/components/pm/Shared";
import { useAllocationReport } from "@/hooks/api/useAllocationReport";
import { useCanEdit } from "@/hooks/usePageAccess";
import type { PcStatus, ReportIssue } from "@/lib/pm/allocationReport";
import AllocationReportSkeleton from "./Skeleton";

const usd = (n: number) => n.toLocaleString("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 0 });
const TH = "px-4 py-3 text-left text-[12px] font-semibold uppercase tracking-wide text-secondary";
const TD = "px-4 py-3 text-[13.5px] text-on-surface";

const PC_CHIP: Record<string, { tone: ChipTone; label: string }> = {
  accepted: { tone: "active", label: "Accepted" },
  accepted_with_warnings: { tone: "warm", label: "Accepted with warnings" },
  rejected: { tone: "failed", label: "Rejected" },
};

// PC's errors/warnings come back as untyped JSON; show strings or {message}.
function issueText(x: unknown): string {
  if (typeof x === "string") return x;
  const m = (x as { message?: unknown } | null)?.message;
  return typeof m === "string" ? m : JSON.stringify(x);
}
const asList = (x: unknown): unknown[] => (Array.isArray(x) ? x : []);

function IssueList({ title, items, error }: { title: string; items: ReportIssue[]; error: boolean }) {
  if (items.length === 0) return null;
  return (
    <div
      className="mb-3 rounded-md border px-4 py-3"
      style={error ? { background: "#ffebee", borderColor: "#ffcdd2", color: "#93000a" } : { background: "#fff6e6", borderColor: "#ffe2b0", color: "#9a5b00" }}
    >
      <div className="flex items-center gap-2 text-[13.5px] font-bold">
        <TriangleAlert size={15} strokeWidth={2} /> {title} ({items.length})
      </div>
      <ul className="mt-1.5 list-disc pl-6 text-[12.5px] leading-[1.6]">
        {items.map((i, k) => <li key={k}><span className="font-mono">{i.path}</span> — {i.message}</li>)}
      </ul>
    </div>
  );
}

function PcBadge({ pc }: { pc: PcStatus | null }) {
  if (!pc) return <Chip tone="review">Waiting for PC</Chip>;
  const c = PC_CHIP[pc.status] ?? { tone: "neutral" as ChipTone, label: pc.status };
  return <Chip tone={c.tone}>{c.label}</Chip>;
}

export default function AllocationReportPage() {
  const { draft, snapshots, loading, error, reload, approve } = useAllocationReport();
  const canEdit = useCanEdit("pm.allocation-report");
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [expanded, setExpanded] = useState<string | null>(null);

  if (loading && !draft) return <AllocationReportSkeleton />;
  if (!draft) return (
    <div className="px-16 py-8">
      <h1 className="text-[28px] font-semibold tracking-[-0.01em] text-on-surface">Daily Portfolio Report</h1>
      <p className="mt-4 text-[14px] text-secondary">{error ?? "Could not load the draft."}</p>
      <Button className="mt-4" variant="secondary" onClick={() => void reload()}>Retry</Button>
    </div>
  );

  const { content } = draft;
  const blocked = draft.errors.length > 0 || draft.activityMissing || !draft.draftDigest;

  const submit = async () => {
    setBusy(true);
    const r = await approve();
    setBusy(false);
    if (r.success) { setConfirming(false); toast.success("Allocation report approved and signed."); return; }
    setConfirming(false);
    if (r.code === "HTTP_409") toast.error("The draft changed (or another report was just approved). Reload and review again.");
    else toast.error(r.error ?? "Approval failed.");
    void reload();
  };

  return (
    <div className="px-16 py-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <h1 className="text-[28px] font-semibold tracking-[-0.01em] text-on-surface">Daily Portfolio Report</h1>
          <p className="mt-2 text-[15px] text-secondary">
            Trade date {draft.tradeDate ?? "—"} · built from IB activity of {draft.sourceDay ?? "—"} · due {draft.deadlineHkt} HKT
          </p>
        </div>
        {canEdit ? (
          <Button icon={Check} disabled={blocked || busy} onClick={() => setConfirming(true)}>Approve &amp; sign</Button>
        ) : (
          <Button variant="secondary" icon={Eye} disabled>View only</Button>
        )}
      </div>

      {draft.activityMissing && (
        <div className="mb-4 rounded-md border border-outline-variant bg-surface-low px-4 py-3 text-[13.5px] text-secondary">
          IB activity statement for {draft.sourceDay} not archived yet — it is retried at the next scheduled fetch
        </div>
      )}

      <IssueList title="Errors — approval is blocked" items={draft.errors} error />
      <IssueList title="Warnings" items={draft.warnings} error={false} />

      {content && (
        <>
          <div className="mb-5 grid grid-cols-2 gap-3.5 md:grid-cols-4">
            {content.models.map((m) => (
              <div key={m.model_code} className="rounded-[14px] border border-outline-variant bg-surface-lowest px-4 py-3.5 shadow-card">
                <div className="text-[12px] font-semibold text-secondary">{m.model_code}</div>
                <div className="mt-1 text-[20px] font-semibold text-on-surface">{usd(m.capital_total_usd)}</div>
                <div className="text-[12px] text-secondary">{m.account_count} accounts</div>
              </div>
            ))}
          </div>

          <Card title={`Accounts (${content.accounts.length})`} pad={false} className="mb-6">
            <div className="overflow-x-auto">
              <table className="w-full">
                <thead className="bg-surface-low">
                  <tr>{["Account", "Client ref", "Model", "Status", "Change", "Capital", "Value at IB", "Cash date", "Mandate", "Permissions"].map((h) => <th key={h} className={TH}>{h}</th>)}</tr>
                </thead>
                <tbody>
                  {content.accounts.map((a) => (
                    <tr key={`${a.ib_account}|${a.model_code}`} className="border-t border-outline-variant">
                      <td className={`${TD} font-mono`}>{a.ib_account}</td>
                      <td className={TD}>{a.client_ref}</td>
                      <td className={TD}>{a.model_code}</td>
                      <td className={TD}>{a.status}</td>
                      <td className={TD}>{a.change}</td>
                      <td className={TD}>{usd(a.capital_usd)}</td>
                      <td className={TD}>{usd(a.account_value_usd)}</td>
                      <td className={TD}>{a.cash_date ?? "—"}</td>
                      <td className={TD}>{a.mandate_ok ? <Chip tone="active">OK</Chip> : <Chip tone="failed">Missing</Chip>}</td>
                      <td className={TD}>{a.permissions.join(", ") || "—"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>
        </>
      )}

      <Card title="Sent reports" pad={false}>
        <table className="w-full">
          <thead className="bg-surface-low">
            <tr>{["#", "Trade date", "Approved", "Models", "Accounts", "PC"].map((h) => <th key={h} className={TH}>{h}</th>)}</tr>
          </thead>
          <tbody>
            {snapshots.length === 0 && <tr><td colSpan={6} className={`${TD} text-secondary`}>No report has been sent yet.</td></tr>}
            {snapshots.map((s) => {
              const issues = [
                ...asList(s.pc?.errors).map((x) => ({ error: true, text: issueText(x) })),
                ...asList(s.pc?.warnings).map((x) => ({ error: false, text: issueText(x) })),
              ];
              return (
                <Fragment key={s.reportId}>
                  <tr
                    className={`border-t border-outline-variant ${issues.length ? "cursor-pointer hover:bg-surface-container" : ""}`}
                    onClick={() => issues.length && setExpanded(expanded === s.reportId ? null : s.reportId)}
                  >
                    <td className={TD}>{s.sequence}</td>
                    <td className={TD}>{s.tradeDate}</td>
                    <td className={TD}>{new Date(s.createdAt).toLocaleString()} · {s.approvedBy}</td>
                    <td className={TD}>{s.modelCount}</td>
                    <td className={TD}>{s.accountCount}</td>
                    <td className={TD}><PcBadge pc={s.pc} /></td>
                  </tr>
                  {expanded === s.reportId && (
                    <tr className="bg-surface-low">
                      <td colSpan={6} className="px-4 py-3">
                        <ul className="list-disc pl-6 text-[12.5px] leading-[1.6]">
                          {issues.map((i, k) => <li key={k} style={{ color: i.error ? "#93000a" : "#9a5b00" }}>{i.text}</li>)}
                        </ul>
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </Card>

      {canEdit && confirming && (
        <Modal
          title={`Approve & sign the ${draft.tradeDate} report?`}
          subtitle="The report is signed and sent to PC. It cannot be edited afterwards."
          onClose={() => { if (!busy) setConfirming(false); }}
          width={470}
          centered
          footer={
            <>
              <Button variant="secondary" className="ml-auto" disabled={busy} onClick={() => setConfirming(false)}>Cancel</Button>
              <Button icon={Check} disabled={busy} onClick={() => void submit()}>{busy ? "Signing…" : "Approve & sign"}</Button>
            </>
          }
        >
          <div className="text-[13.5px] leading-[1.6] text-secondary">
            <b className="text-on-surface">{content?.accounts.length ?? 0} accounts</b> across {content?.models.length ?? 0} models
            {draft.warnings.length > 0 && <> with {draft.warnings.length} warning(s)</>}.
          </div>
        </Modal>
      )}
    </div>
  );
}
