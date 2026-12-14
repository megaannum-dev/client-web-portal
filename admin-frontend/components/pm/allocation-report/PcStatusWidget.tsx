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

export function PcStatusWidget({
  snapshots,
  selectedIndex,
  onSelect,
}: {
  snapshots: SnapshotView[];
  selectedIndex?: number;
  onSelect?: (index: number) => void;
}) {
  const [modalSnapshot, setModalSnapshot] = useState<SnapshotView | null>(null);

  if (snapshots.length === 0) return null;

  const isSelectable = Boolean(onSelect) && snapshots.length > 1;
  const activeIdx = selectedIndex ?? 0;

  const modalPc = modalSnapshot?.pc ?? null;
  const modalErrorCount = modalPc?.errors.length ?? 0;
  const modalWarnCount = modalPc?.warnings.length ?? 0;

  return (
    <>
      <div className="flex flex-col gap-2.5">
        {snapshots.map((snap, idx) => {
          const pc = snap.pc ?? null;
          const errorCount = pc?.errors.length ?? 0;
          const warnCount = pc?.warnings.length ?? 0;
          const isSelected = isSelectable && activeIdx === idx;
          const key = snap.report_id ?? `${snap.trade_date}-${snap.sequence}-${idx}`;
          const shortId = snap.report_id ? snap.report_id.slice(-8) : null;

          const summaryContent = (
            <>
              <div className="flex flex-wrap items-center gap-3">
                <span className="text-[11.5px] font-bold uppercase tracking-[0.05em] text-secondary">
                  PC Status
                </span>
                <PcBadge pc={pc} />
                <span className="text-[13px] text-secondary">
                  Snapshot <b className="text-on-surface">#{snap.sequence}</b> · Trade date{" "}
                  <b className="text-on-surface">{snap.trade_date}</b> · Approved by{" "}
                  <b className="text-on-surface">{snap.approved_by ?? "—"}</b>
                  {snap.as_of && (
                    <> · {new Date(snap.as_of).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</>
                  )}
                  {shortId && (
                    <>
                      {" "}
                      · <span className="font-mono text-[12px]">{shortId}</span>
                    </>
                  )}
                </span>
              </div>
              <div className="flex items-center gap-2 text-[12.5px] font-semibold text-primary">
                {(errorCount > 0 || warnCount > 0) && (
                  <span className="text-secondary">
                    {[
                      errorCount > 0
                        ? `${errorCount} error${errorCount === 1 ? "" : "s"}`
                        : null,
                      warnCount > 0
                        ? `${warnCount} warning${warnCount === 1 ? "" : "s"}`
                        : null,
                    ]
                      .filter(Boolean)
                      .join(" · ")}
                  </span>
                )}
                <span>Details</span>
                <ChevronRight size={15} strokeWidth={2} />
              </div>
            </>
          );

          if (!isSelectable) {
            return (
              <button
                key={key}
                type="button"
                onClick={() => setModalSnapshot(snap)}
                className="flex w-full cursor-pointer flex-wrap items-center justify-between gap-3 rounded-[14px] border border-outline-variant bg-surface-lowest px-4 py-3 text-left shadow-card transition-colors hover:bg-surface-low"
              >
                {summaryContent}
              </button>
            );
          }

          return (
            <div
              key={key}
              className={`flex flex-wrap items-center gap-3 rounded-[14px] border bg-surface-lowest px-4 py-3 shadow-card transition-colors ${
                isSelected ? "border-primary" : "border-outline-variant"
              }`}
            >
              <button
                type="button"
                aria-pressed={isSelected}
                onClick={() => onSelect?.(idx)}
                className={`cursor-pointer rounded-md border px-2.5 py-1 text-[12px] font-semibold transition-colors ${
                  isSelected
                    ? "border-primary bg-primary-fixed text-primary"
                    : "border-outline-variant bg-surface-low text-secondary hover:text-on-surface"
                }`}
              >
                {isSelected ? "Viewing" : "View snapshot"}
              </button>
              <button
                type="button"
                onClick={() => setModalSnapshot(snap)}
                className="flex flex-1 cursor-pointer flex-wrap items-center justify-between gap-3 text-left"
              >
                {summaryContent}
              </button>
            </div>
          );
        })}
      </div>

      {modalSnapshot && (
        <Modal
          title={`PC Status · Snapshot #${modalSnapshot.sequence}`}
          subtitle={`Trade date ${modalSnapshot.trade_date}`}
          onClose={() => setModalSnapshot(null)}
          width={560}
          centered
          footer={
            <Button
              variant="secondary"
              className="ml-auto"
              onClick={() => setModalSnapshot(null)}
            >
              Close
            </Button>
          }
        >
          <div className="flex flex-col gap-3.5">
            <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
              <Fact label="Status" value={<PcBadge pc={modalPc} />} />
              <Fact
                label="Checked time"
                value={
                  <span className="text-[13.5px] font-semibold">
                    {modalPc
                      ? new Date(modalPc.checkedAt).toLocaleString()
                      : "Not checked yet"}
                  </span>
                }
              />
              <Fact
                label="Approved"
                value={
                  <span className="text-[13.5px] font-semibold">
                    {modalSnapshot.approved_by ?? "—"}
                    {modalSnapshot.as_of
                      ? ` · ${new Date(modalSnapshot.as_of).toLocaleString()}`
                      : ""}
                  </span>
                }
                span
              />
              <Fact
                label="Report ID"
                value={
                  <span className="break-all font-mono text-[12.5px] font-semibold">
                    {modalSnapshot.report_id ?? "—"}
                  </span>
                }
                span
              />
            </div>

            {!modalPc ? (
              <div className="rounded-md border border-outline-variant bg-surface-low px-4 py-3 text-[13px] text-secondary">
                Portfolio Commander has not recorded a check result for this snapshot yet.
              </div>
            ) : modalErrorCount === 0 && modalWarnCount === 0 ? (
              <div
                className="rounded-md border px-4 py-3 text-[13px] font-medium"
                style={{
                  background: "#f0fdf4",
                  borderColor: "#bbf7d0",
                  color: "#15803d",
                }}
              >
                No errors or warnings reported by Portfolio Commander.
              </div>
            ) : (
              <>
                <PcIssueSection title="Errors" items={modalPc.errors} error />
                <PcIssueSection
                  title="Warnings"
                  items={modalPc.warnings}
                  error={false}
                />
              </>
            )}
          </div>
        </Modal>
      )}
    </>
  );
}
