"use client";

import { useState } from "react";
import { ChevronRight, TriangleAlert } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Chip, type ChipTone } from "@/components/ui/Chip";
import { Fact, Modal } from "@/components/pm/Shared";
import type { PcStatus, SnapshotView } from "@/lib/pm/allocationReport";

const PC_CHIP: Record<string, { tone: ChipTone; label: string }> = {
  accepted: { tone: "active", label: "Accepted" },
  accepted_with_warnings: { tone: "warm", label: "Accepted with warnings" },
  rejected: { tone: "failed", label: "Rejected" },
};

export function PcBadge({ pc }: { pc: PcStatus | null }) {
  if (!pc) return <Chip tone="review">Waiting for PC</Chip>;
  const c = PC_CHIP[pc.status] ?? {
    tone: "neutral" as ChipTone,
    label: pc.status,
  };
  return <Chip tone={c.tone}>{c.label}</Chip>;
}

function splitPcIssue(line: string): { field: string | null; detail: string } {
  const idx = line.indexOf(": ");
  if (idx <= 0) return { field: null, detail: line };
  return { field: line.slice(0, idx), detail: line.slice(idx + 2) };
}

function PcIssueSection({
  title,
  items,
  error,
}: {
  title: string;
  items: string[];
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
      <div className="flex items-center gap-2 text-[13px] font-bold">
        <TriangleAlert size={14} strokeWidth={2} /> {title} ({items.length})
      </div>
      <ul className="mt-1.5 list-disc pl-5 text-[12.5px] leading-[1.6]">
        {items.map((raw, k) => {
          const { field, detail } = splitPcIssue(raw);
          return (
            <li key={k}>
              {field ? (
                <>
                  <span className="font-mono font-semibold">{field}</span>: {detail}
                </>
              ) : (
                detail
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}

export function PcStatusWidget({ snapshot }: { snapshot: SnapshotView }) {
  const [open, setOpen] = useState(false);
  const pc = snapshot.pc;
  const errorCount = pc?.errors.length ?? 0;
  const warnCount = pc?.warnings.length ?? 0;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        className="flex w-full cursor-pointer flex-wrap items-center justify-between gap-3 rounded-[14px] border border-outline-variant bg-surface-lowest px-4 py-3 text-left shadow-card transition-colors hover:bg-surface-low"
      >
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-[11.5px] font-bold uppercase tracking-[0.05em] text-secondary">
            PC Status
          </span>
          <PcBadge pc={pc} />
          <span className="text-[13px] text-secondary">
            Snapshot <b className="text-on-surface">#{snapshot.sequence}</b> · Trade date{" "}
            <b className="text-on-surface">{snapshot.tradeDate}</b> · Approved by{" "}
            <b className="text-on-surface">{snapshot.approvedBy}</b>
          </span>
        </div>
        <div className="flex items-center gap-2 text-[12.5px] font-semibold text-primary">
          {(errorCount > 0 || warnCount > 0) && (
            <span className="text-secondary">
              {[
                errorCount > 0 ? `${errorCount} error${errorCount === 1 ? "" : "s"}` : null,
                warnCount > 0 ? `${warnCount} warning${warnCount === 1 ? "" : "s"}` : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          )}
          <span>Details</span>
          <ChevronRight size={15} strokeWidth={2} />
        </div>
      </button>

      {open && (
        <Modal
          title={`PC Status · Snapshot #${snapshot.sequence}`}
          subtitle={`Trade date ${snapshot.tradeDate} · IB activity ${snapshot.sourceDay}`}
          onClose={() => setOpen(false)}
          width={560}
          centered
          footer={
            <Button variant="secondary" className="ml-auto" onClick={() => setOpen(false)}>
              Close
            </Button>
          }
        >
          <div className="flex flex-col gap-3.5">
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <Fact label="Status" value={<PcBadge pc={pc} />} />
              <Fact
                label="Checked time"
                value={
                  <span className="text-[13.5px] font-semibold">
                    {pc ? new Date(pc.checkedAt).toLocaleString() : "Not checked yet"}
                  </span>
                }
              />
              <Fact
                label="Approved"
                value={
                  <span className="text-[13.5px] font-semibold">
                    {snapshot.approvedBy} · {new Date(snapshot.createdAt).toLocaleString()}
                  </span>
                }
                span
              />
              <Fact
                label="Report ID"
                value={
                  <span className="break-all font-mono text-[12.5px] font-semibold">
                    {snapshot.reportId}
                  </span>
                }
                span
              />
            </div>

            {!pc ? (
              <div className="rounded-md border border-outline-variant bg-surface-low px-4 py-3 text-[13px] text-secondary">
                Portfolio Commander has not recorded a check result for this snapshot yet.
              </div>
            ) : errorCount === 0 && warnCount === 0 ? (
              <div
                className="rounded-md border px-4 py-3 text-[13px] font-medium"
                style={{ background: "#f0fdf4", borderColor: "#bbf7d0", color: "#15803d" }}
              >
                No errors or warnings reported by Portfolio Commander.
              </div>
            ) : (
              <>
                <PcIssueSection title="Errors" items={pc.errors} error />
                <PcIssueSection title="Warnings" items={pc.warnings} error={false} />
              </>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}
