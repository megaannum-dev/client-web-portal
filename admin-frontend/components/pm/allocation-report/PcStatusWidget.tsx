"use client";

import { useState } from "react";
import { ChevronRight, ShieldCheck, TriangleAlert } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Chip, type ChipTone } from "@/components/ui/Chip";
import { Fact, Modal } from "@/components/pm/Shared";
import type {
  DraftSchemaWarning,
  PcStatus,
  SnapshotView,
} from "@/lib/pm/allocationReport";

const PC_CHIP: Record<string, { tone: ChipTone; label: string }> = {
  accepted: { tone: "active", label: "Accepted" },
  accepted_with_warnings: { tone: "warm", label: "Accepted with warnings" },
  rejected: { tone: "failed", label: "Rejected" },
};

const PC_TAG_STYLES: Record<
  string,
  { label: string; button: string; dot: string }
> = {
  accepted: {
    label: "Accepted",
    button:
      "border-success/30 bg-success-container text-success-on-container",
    dot: "bg-success",
  },
  accepted_with_warnings: {
    label: "Accepted with warnings",
    button:
      "border-caution/30 bg-caution-container text-caution-on-container",
    dot: "bg-caution",
  },
  rejected: {
    label: "Rejected",
    button: "border-error/30 bg-error-container text-error-on-container",
    dot: "bg-error",
  },
};

const PC_TAG_WAITING = {
  label: "Waiting for PC",
  button:
    "border-tertiary-fixed-dim bg-tertiary-fixed text-tertiary-on-fixed",
  dot: "bg-tertiary",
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
  const rawField = line.slice(0, idx);
  const detail = line.slice(idx + 2);
  const dotIdx = rawField.indexOf(".");
  let formattedField = rawField;
  if (dotIdx > 0 && dotIdx < rawField.length - 1) {
    const entity = rawField.slice(0, dotIdx);
    const attr = rawField
      .slice(dotIdx + 1)
      .split("_")
      .filter(Boolean)
      .map((w) => w.charAt(0).toUpperCase() + w.slice(1).toLowerCase())
      .join(" ");
    if (attr) {
      formattedField = `${entity} · ${attr}`;
    }
  }
  return { field: formattedField, detail };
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
      className={[
        "rounded border px-4 py-3",
        error
          ? "border-error/30 bg-warning-container text-error-on-container"
          : "border-caution/30 bg-caution-container text-caution-on-container",
      ].join(" ")}
    >
      <div className="flex items-center gap-2 text-[13px] font-bold">
        <TriangleAlert size={14} strokeWidth={1.75} /> {title} ({items.length})
      </div>
      <ul className="mt-1.5 list-disc pl-5 text-[12.5px] leading-[1.6]">
        {items.map((raw, k) => {
          const { field, detail } = splitPcIssue(raw);
          return (
            <li key={k}>
              {field ? (
                <>
                  <strong className="font-bold text-on-surface">{field}</strong>: {detail}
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

function PcStatusDetailModal({
  snapshot,
  onClose,
}: {
  snapshot: SnapshotView;
  onClose: () => void;
}) {
  const pc = snapshot.pc ?? null;
  const errorCount = pc?.errors.length ?? 0;
  const warnCount = pc?.warnings.length ?? 0;
  const approverLabel = snapshot.approved_by_name ?? snapshot.approved_by ?? "—";

  return (
    <Modal
      title={`PC Status · Snapshot #${snapshot.sequence}`}
      subtitle={`Trade date ${snapshot.trade_date}`}
      onClose={onClose}
      width={560}
      centered
      footer={
        <Button variant="secondary" className="ml-auto" onClick={onClose}>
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
                {pc
                  ? new Date(pc.checkedAt).toLocaleString()
                  : "Not checked yet"}
              </span>
            }
          />
          <Fact
            label="Approved"
            value={
              <span className="text-[13.5px] font-semibold">
                {approverLabel}
                {snapshot.as_of
                  ? ` · ${new Date(snapshot.as_of).toLocaleString()}`
                  : ""}
              </span>
            }
            span
          />
          <Fact
            label="Report ID"
            value={
              <span className="break-all font-mono text-[12.5px] font-semibold">
                {snapshot.report_id ?? "—"}
              </span>
            }
            span
          />
        </div>

        {!pc ? (
          <div className="rounded border border-outline-variant bg-surface-low px-4 py-3 text-[13px] text-secondary">
            Portfolio Commander has not recorded a check result for this snapshot yet.
          </div>
        ) : errorCount === 0 && warnCount === 0 ? (
          <div className="rounded border border-success/30 bg-success-container px-4 py-3 text-[13px] font-medium text-success-on-container">
            No errors or warnings reported by Portfolio Commander.
          </div>
        ) : (
          <>
            <PcIssueSection title="Errors" items={pc.errors} error />
            <PcIssueSection
              title="Warnings"
              items={pc.warnings}
              error={false}
            />
          </>
        )}
      </div>
    </Modal>
  );
}

/** Upper-right clickable PC Status tag for an active approved snapshot view. */
export function PcStatusTag({ snapshot }: { snapshot: SnapshotView }) {
  const [open, setOpen] = useState(false);
  const pc = snapshot.pc ?? null;
  const style = !pc
    ? PC_TAG_WAITING
    : (PC_TAG_STYLES[pc.status] ?? {
        label: pc.status,
        button: "border-outline-variant bg-surface-low text-secondary",
        dot: "bg-outline",
      });

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title="Click to inspect Portfolio Commander status details"
        className={[
          "inline-flex h-10 cursor-pointer items-center gap-2.5 rounded border px-3.5 text-left transition-all duration-150",
          "hover:-translate-y-px hover:shadow-hover focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30",
          style.button,
        ].join(" ")}
      >
        <span className={["h-2 w-2 shrink-0 rounded-full", style.dot].join(" ")} />
        <span className="flex flex-col leading-[1.15]">
          <span className="text-[10px] font-bold uppercase tracking-[0.06em] opacity-80">
            PC Status
          </span>
          <span className="whitespace-nowrap text-[13.5px] font-bold">
            {style.label}
          </span>
        </span>
        <ChevronRight size={15} strokeWidth={1.75} className="shrink-0 opacity-80" />
      </button>

      {open && (
        <PcStatusDetailModal
          snapshot={snapshot}
          onClose={() => setOpen(false)}
        />
      )}
    </>
  );
}

export function ValidationWarningsBox({
  warnings,
  title,
  intro = "Problematic cells are highlighted in orange in the table below. Approval remains enabled.",
}: {
  warnings: DraftSchemaWarning[];
  title?: string;
  intro?: string;
}) {
  if (warnings.length === 0) return null;
  const heading =
    title ?? `Server-side validation warnings (${warnings.length})`;
  return (
    <div className="rounded border border-caution/30 bg-caution-container px-4 py-3 text-[13px] text-caution-on-container">
      <div className="mb-1.5 flex items-center gap-2 font-bold">
        <TriangleAlert size={16} strokeWidth={1.75} className="shrink-0" />
        <span>{heading}</span>
      </div>
      {intro && <p className="mb-2 text-[12.5px]">{intro}</p>}
      <ul className="list-disc pl-5 text-[12.5px] leading-[1.6]">
        {warnings.map((w, idx) => (
          <li key={`${w.path}-${idx}`}>
            <strong className="font-bold text-on-surface">
              {w.refLabel ?? w.path}
            </strong>{" "}
            — {w.message}
          </li>
        ))}
      </ul>
    </div>
  );
}

/** Secondary/tertiary server-side JSON Schema v1.0 validation button + detail modal. */
export function ValidationIconButton({
  warnings = [],
  subtitle = "JSON Schema v1.0",
}: {
  warnings?: DraftSchemaWarning[];
  subtitle?: string;
}) {
  const [open, setOpen] = useState(false);
  const warnCount = warnings.length;
  const hasWarnings = warnCount > 0;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title="Server-side schema validation — click for details"
        className={[
          "inline-flex h-10 cursor-pointer items-center justify-center gap-1.5 rounded border px-3 text-[12.5px] font-semibold transition-all duration-150",
          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/30",
          hasWarnings
            ? "border-caution/30 bg-caution-container text-caution-on-container hover:border-caution/60 hover:bg-caution-container/80"
            : "border-outline-variant bg-surface-lowest text-tertiary hover:border-outline hover:bg-surface-container hover:text-on-surface",
        ].join(" ")}
      >
        {hasWarnings ? (
          <TriangleAlert size={16} strokeWidth={1.75} className="shrink-0" />
        ) : (
          <ShieldCheck size={16} strokeWidth={1.75} className="shrink-0" />
        )}
        <span>Validation</span>
        {hasWarnings && (
          <span className="inline-flex h-[18px] min-w-[18px] items-center justify-center rounded-full bg-caution px-1.5 text-[11px] font-bold leading-none text-caution-foreground tabular-nums">
            {warnCount}
          </span>
        )}
      </button>

      {open && (
        <Modal
          title="Server-side Validation"
          subtitle={subtitle}
          onClose={() => setOpen(false)}
          width={560}
          centered
          footer={
            <Button
              variant="secondary"
              className="ml-auto"
              onClick={() => setOpen(false)}
            >
              Close
            </Button>
          }
        >
          {!hasWarnings ? (
            <div className="rounded border border-success/30 bg-success-container px-4 py-3 text-[13px] text-success-on-container">
              <div className="mb-1 flex items-center gap-2 font-bold">
                <ShieldCheck size={16} strokeWidth={1.75} />
                All server-side checks passed
              </div>
              <p>No JSON Schema v1.0 warnings were found for this view.</p>
            </div>
          ) : (
            <ValidationWarningsBox warnings={warnings} />
          )}
        </Modal>
      )}
    </>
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
          const approverLabel = snap.approved_by_name ?? snap.approved_by ?? "—";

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
                  <b className="text-on-surface">{approverLabel}</b>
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
                <ChevronRight size={15} strokeWidth={1.75} />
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
        <PcStatusDetailModal
          snapshot={modalSnapshot}
          onClose={() => setModalSnapshot(null)}
        />
      )}
    </>
  );
}
