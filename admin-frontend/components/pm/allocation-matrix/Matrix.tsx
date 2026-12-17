"use client";

import { useLayoutEffect, useRef, useState } from "react";
import { Briefcase } from "@/lib/icons";
import { type AllocationView } from "@/lib/pm/allocation";
import type { BookCode, DraftDistributions } from "@/lib/pm/types";
import { fmtMoneyShort } from "@/lib/pm/format";
import { BOOK_CHIP, BookChip } from "@/components/rm/BookAccountStack";
import { type Toggle } from "./ViewToggle";

type BookAccount = { book: BookCode; account: string | null };

/* ============================================================
   THE MATRIX  (client rows × active-model columns)
   ============================================================ */
export const TH =
  "border-b-0 bg-surface-low px-4 py-[13px] text-left align-top text-[11px] font-bold uppercase tracking-[0.05em] text-secondary whitespace-nowrap";

function accountTitle(accounts: BookAccount[]): string {
  return accounts.map((row) => `${BOOK_CHIP[row.book]} ${row.account ?? "—"}`).join("\n");
}

function AccountLine({ row }: { row: BookAccount }) {
  return (
    <span className="inline-flex items-center gap-1">
      <BookChip code={row.book} />
      <span>{row.account ?? "—"}</span>
    </span>
  );
}

function CellAccounts({ accounts }: { accounts: BookAccount[] }) {
  const ref = useRef<HTMLDivElement>(null);
  const signature = accounts.map((row) => `${row.book}:${row.account ?? ""}`).join("|");
  const [collapsedFor, setCollapsedFor] = useState<string | null>(null);
  const collapsed = collapsedFor === signature;

  useLayoutEffect(() => {
    if (collapsed) return;
    const el = ref.current;
    if (!el) return;
    setCollapsedFor(el.scrollHeight > el.clientHeight + 1 ? signature : null);
  }, [signature, collapsed]);

  if (accounts.length === 0) return null;
  const title = accountTitle(accounts);
  const lineClass = "mt-0.5 flex flex-col items-start gap-0.5 text-[10.5px] font-semibold tabular-nums text-outline";

  if (collapsed) {
    return (
      <div title={title} className={lineClass}>
        <AccountLine row={accounts[0]} />
        <span>+{accounts.length - 1}</span>
      </div>
    );
  }

  return (
    <div ref={ref} title={title} className={`${lineClass} max-h-16 overflow-hidden`}>
      {accounts.map((row) => (
        <AccountLine key={row.book} row={row} />
      ))}
    </div>
  );
}

export function Matrix({
  data, view, isOpen = false, draftSplits, onOpen,
}: {
  data: AllocationView;
  view: Toggle;
  isOpen?: boolean;
  draftSplits?: DraftDistributions;
  onOpen: (cid: string, mid: string) => void;
}) {
  const cols = data.liveModels;

  const cellPrimary = (units: number, mid: string): string => {
    if (view === "pct") {
      const t = data.colUnits(mid);
      return t ? Math.round((units / t) * 100) + "%" : "0%";
    }
    return units + "×";
  };

  return (
    <div className="overflow-hidden rounded-lg border border-outline-variant bg-surface-lowest shadow-card">
      <div className="overflow-x-auto">
        <table className="w-full min-w-[680px] border-collapse">
          <thead>
            <tr>
              <th className={`${TH} sticky left-0 z-[1]`}>Client \ Model</th>
              {cols.map((m) => (
                <th key={m.id} className={`${TH} min-w-[150px]`}>
                  <div className="text-[13.5px] font-bold normal-case tracking-[-0.01em] text-on-surface">
                    {m.name}
                  </div>
                  <div className="mt-[3px] flex items-center gap-[5px] text-[11px] font-semibold normal-case tracking-[0.02em] text-secondary">
                    <Briefcase size={10} strokeWidth={2} />{m.masterIb ?? "—"} master
                  </div>
                  <div className="mt-0.5 text-[11px] font-semibold normal-case tracking-[0.02em] text-secondary">
                    {fmtMoneyShort(m.size)} / unit
                  </div>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.clients.map((c) => (
              <tr key={c.id}>
                <td className="sticky left-0 z-[1] whitespace-nowrap border-t border-outline-variant bg-surface-lowest px-4 py-[13px]">
                  <div className="text-[14px] font-bold text-on-surface">{c.name}</div>
                </td>
                {cols.map((m) => (
                  <MatrixCell
                    key={m.id}
                    data={data}
                    cid={c.id}
                    mid={m.id}
                    isOpen={isOpen}
                    draftSplit={isOpen ? draftSplits?.[`${c.id}-${m.id}`] : undefined}
                    primary={cellPrimary}
                    onOpen={onOpen}
                  />
                ))}
              </tr>
            ))}
            <tr>
              <td className="sticky left-0 z-[1] whitespace-nowrap border-t-2 border-outline bg-surface-low px-4 py-[13px] text-[12.5px] font-bold text-on-surface">
                Total per model
              </td>
              {cols.map((m) => {
                const u = data.colUnits(m.id);
                const f = data.colFund(m.id);
                return (
                  <td key={m.id} className="border-t-2 border-outline bg-surface-low px-4 py-[13px]">
                    <div className="text-[15px] font-bold tabular-nums text-on-surface">
                      {view === "pct" ? "100%" : u + "×"}
                    </div>
                    <div className="mt-[3px] text-[12px] font-semibold tabular-nums text-secondary">
                      {fmtMoneyShort(f)}
                    </div>
                  </td>
                );
              })}
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  );
}

export function MatrixCell({
  data, cid, mid, isOpen = false, draftSplit, primary, onOpen,
}: {
  data: AllocationView;
  cid: string;
  mid: string;
  isOpen?: boolean;
  draftSplit?: Partial<Record<BookCode, number>>;
  primary: (units: number, mid: string) => string;
  onOpen: (cid: string, mid: string) => void;
}) {
  const [hover, setHover] = useState(false);
  const cell = data.cell(cid, mid);

  if (!cell || !cell.units) {
    return (
      <td className="min-w-[150px] border-t border-outline-variant px-4 py-3 align-top">
        <span className="text-outline">—</span>
      </td>
    );
  }
  const needsResplit = Boolean(isOpen && cell.mismatch && !draftSplit);
  const hasDraft = Boolean(isOpen && draftSplit);
  const bg = needsResplit
    ? (hover ? "#ffedd1" : "#fff6e6")
    : (hover ? "rgb(var(--color-surface-low))" : "transparent");

  return (
    <td
      className="min-w-[150px] cursor-pointer border-t border-outline-variant px-4 py-3 align-top transition-colors"
      style={{ background: bg }}
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onClick={() => onOpen(cid, mid)}
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-[17px] font-bold tabular-nums tracking-[-0.01em] text-on-surface">
          {primary(cell.units, mid)}
        </span>
        {needsResplit && (
          <span
            className="rounded-full px-1.5 py-[1px] text-[10px] font-bold uppercase tracking-[0.04em]"
            style={{ background: "#ffe2b0", color: "#9a5b00" }}
          >
            Re-split
          </span>
        )}
        {!needsResplit && hasDraft && (
          <span className="rounded-full bg-primary-fixed px-1.5 py-[1px] text-[10px] font-bold uppercase tracking-[0.04em] text-primary">
            Edited
          </span>
        )}
      </div>
      <div className="mt-[3px] text-[12.5px] font-semibold tabular-nums text-secondary">
        {fmtMoneyShort(data.cellFund(cid, mid))}
      </div>
      <CellAccounts accounts={cell.accounts} />
    </td>
  );
}
