"use client";

import { useMemo, useState } from "react";
import { toast } from "sonner";
import { RotateCcw, TriangleAlert, X } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Fact } from "@/components/pm/Shared";
import { BookChip } from "@/components/rm/BookAccountStack";
import { evenSplitCapital, type AllocationView } from "@/lib/pm/allocation";
import type { BookCode } from "@/lib/pm/types";
import { fmtMoney, fmtMoneyShort } from "@/lib/pm/format";

/* ============================================================
   FLOATING ALLOCATION DETAIL  (framing A — rounded card from right)
   ============================================================ */
export function DetailPanel({
  data,
  period,
  cid,
  mid,
  isOpen = false,
  canEdit = false,
  draftSplit,
  onSaveSplit,
  onClearSplit,
  onClose,
}: {
  data: AllocationView;
  period: string;
  cid: string;
  mid: string;
  isOpen?: boolean;
  canEdit?: boolean;
  draftSplit?: Partial<Record<BookCode, number>>;
  onSaveSplit?: (split: Record<BookCode, number>) => void;
  onClearSplit?: () => void;
  onClose: () => void;
}) {
  const c = data.clientById(cid);
  const m = data.modelById(mid);
  const cell = data.cell(cid, mid);

  const fund = cell ? data.cellFund(cid, mid) : 0;
  const expectedTotal = Math.round(fund);
  const editable = Boolean(isOpen && canEdit && cell && cell.accounts.length > 1);

  const activeCapitalByBook = useMemo(() => {
    const map: Partial<Record<BookCode, number>> = {};
    if (!cell) return map;
    for (const row of cell.accounts) {
      map[row.book] = draftSplit?.[row.book] ?? row.capital ?? 0;
    }
    return map;
  }, [cell, draftSplit]);

  const [inputs, setInputs] = useState<Partial<Record<BookCode, string>>>(() => {
    const initial: Partial<Record<BookCode, string>> = {};
    if (!cell) return initial;
    for (const row of cell.accounts) {
      initial[row.book] = String(draftSplit?.[row.book] ?? row.capital ?? 0);
    }
    return initial;
  });

  if (!c || !m || !cell) return null;

  const parsedEntries: Record<string, number> = {};
  let allValid = true;
  let enteredTotal = 0;
  for (const row of cell.accounts) {
    const raw = (inputs[row.book] ?? "").trim();
    if (!/^\d+$/.test(raw)) {
      allValid = false;
      continue;
    }
    const num = Number.parseInt(raw, 10);
    if (!Number.isSafeInteger(num) || num < 0) {
      allValid = false;
      continue;
    }
    parsedEntries[row.book] = num;
    enteredTotal += num;
  }

  const diff = enteredTotal - expectedTotal;
  const isSumExact = allValid && enteredTotal === expectedTotal;
  const isDirty = cell.accounts.some(
    (row) => parsedEntries[row.book] !== (activeCapitalByBook[row.book] ?? 0),
  );
  const needsResplitNotice = Boolean(isOpen && cell.mismatch && !draftSplit);

  const handleInputChange = (book: BookCode, raw: string) => {
    const digitsOnly = raw.replace(/\D/g, "");
    setInputs((prev) => ({ ...prev, [book]: digitsOnly }));
  };

  const handleResetEven = () => {
    const even = evenSplitCapital(
      fund,
      cell.accounts.map((a) => a.book),
    );
    const next: Partial<Record<BookCode, string>> = {};
    for (const row of cell.accounts) {
      next[row.book] = String(even[row.book] ?? 0);
    }
    setInputs(next);
  };

  const handleApply = () => {
    if (!isSumExact) return;
    const nextSplit = {} as Record<BookCode, number>;
    for (const row of cell.accounts) {
      nextSplit[row.book] = parsedEntries[row.book];
    }
    const matchesServer =
      !cell.mismatch &&
      cell.accounts.every((row) => nextSplit[row.book] === (row.capital ?? 0));
    if (matchesServer) {
      onClearSplit?.();
    } else {
      onSaveSplit?.(nextSplit);
    }
    toast.success("Draft split updated.");
  };

  return (
    <>
      <div
        onClick={onClose}
        className="absolute inset-0 z-[8]"
        style={{ background: "rgba(40,38,34,0.18)" }}
      />
      <div
        className="absolute bottom-[18px] right-[18px] top-[18px] z-[9] flex w-[432px] max-w-[calc(100%-36px)] flex-col overflow-hidden rounded-[18px] border border-outline-variant bg-surface-lowest shadow-overlay"
      >
        <div className="flex-none border-b border-outline-variant px-[22px] pb-4 pt-[18px]">
          <div className="flex items-start justify-between gap-3">
            <div>
              <div className="text-[20px] font-bold tracking-[-0.01em]">
                {c.name} <span className="font-semibold text-secondary">×</span> {m.name}
              </div>
              <div className="mt-1 text-[13px] text-secondary">
                pre-trade allocation · {period}
              </div>
            </div>
            <button
              type="button"
              onClick={onClose}
              aria-label="Close"
              className="flex flex-none cursor-pointer p-[3px] text-secondary"
            >
              <X size={18} strokeWidth={2} />
            </button>
          </div>
        </div>
        <div className="flex-1 overflow-y-auto px-[22px] py-5">
          <div className="grid grid-cols-2 gap-[11px]">
            <Fact label="Model units" value={cell.units + "×"} />
            <Fact label="Account fund" value={fmtMoney(fund)} />
            <Fact label="Model size" value={fmtMoneyShort(m.size)} sub="/ unit" />
            <Fact label="Min account fund" value={fmtMoney(m.size)} sub="= 1 unit" />
            <Fact label="Model IB account" value={m.masterIb ?? "—"} sub="master" />

            <div className="col-span-2 mt-1 flex items-center justify-between text-[10.5px] font-bold uppercase tracking-[0.05em] text-secondary">
              <span>Client accounts</span>
              {editable && (
                <span className="font-semibold normal-case tracking-normal text-secondary">
                  Whole-dollar split
                </span>
              )}
            </div>

            {needsResplitNotice && (
              <div
                className="col-span-2 flex items-start gap-2.5 rounded-[10px] border px-3 py-2.5 text-[12px] font-semibold leading-[1.45]"
                style={{ color: "#9a5b00", background: "#fff6e6", borderColor: "#ffe2b0" }}
              >
                <TriangleAlert size={15} strokeWidth={2} className="mt-px flex-none" />
                <span>
                  Account Fund changed since the last confirmed snapshot. Update the amounts below to sum to {fmtMoney(expectedTotal)}.
                </span>
              </div>
            )}

            {editable ? (
              <>
                {cell.accounts.map((row) => (
                  <div
                    key={row.book}
                    className="col-span-2 flex items-center justify-between gap-3 rounded-[10px] bg-surface-low px-[13px] py-[10px]"
                  >
                    <div className="min-w-0">
                      <div className="flex items-center gap-1.5">
                        <BookChip code={row.book} is_full_label={true} />
                      </div>
                      <div className="mt-1.5 font-mono text-[14px] font-bold text-on-surface">
                        {row.account ?? "—"}
                      </div>
                    </div>
                    <div className="flex w-[148px] flex-none items-center rounded border border-outline-variant bg-surface-lowest px-2.5 py-1.5 focus-within:border-primary">
                      <span className="mr-1 text-[13px] font-semibold text-secondary">$</span>
                      <input
                        type="text"
                        inputMode="numeric"
                        aria-label={`${row.book} capital USD`}
                        value={inputs[row.book] ?? ""}
                        onChange={(e) => handleInputChange(row.book, e.target.value)}
                        className="w-full bg-transparent text-right text-[14px] font-bold tabular-nums text-on-surface outline-none"
                      />
                    </div>
                  </div>
                ))}

                <div className="col-span-2 flex items-center justify-between rounded-[10px] border border-outline-variant bg-surface px-3 py-2.5 text-[12.5px]">
                  <span className="font-semibold text-secondary tabular-nums">
                    Assigned <strong className="text-on-surface">{fmtMoney(enteredTotal)}</strong> / {fmtMoney(expectedTotal)}
                  </span>
                  {isSumExact ? (
                    <span className="rounded-full bg-emerald-50 px-2 py-0.5 text-[11px] font-bold text-emerald-700">
                      Balanced
                    </span>
                  ) : !allValid ? (
                    <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-bold text-amber-800">
                      Enter whole dollars
                    </span>
                  ) : diff > 0 ? (
                    <span className="rounded-full bg-red-50 px-2 py-0.5 text-[11px] font-bold text-red-700 tabular-nums">
                      +{fmtMoney(diff)} over
                    </span>
                  ) : (
                    <span className="rounded-full bg-amber-50 px-2 py-0.5 text-[11px] font-bold text-amber-800 tabular-nums">
                      {fmtMoney(-diff)} remaining
                    </span>
                  )}
                </div>
              </>
            ) : (
              cell.accounts.map((row) => {
                const displayCapital = activeCapitalByBook[row.book] ?? 0;
                return (
                  <Fact
                    key={row.book}
                    label={<BookChip code={row.book} is_full_label={true} />}
                    value={row.account ?? "—"}
                    sub={`${fmtMoney(displayCapital)} allocated`}
                  />
                );
              })
            )}
          </div>
        </div>
        {editable && (
          <div className="flex-none border-t border-outline-variant bg-surface-low px-[22px] py-3.5">
            <div className="mb-2.5 text-[11.5px] text-secondary">
              Saved when you confirm the allocation.
            </div>
            <div className="flex items-center justify-between gap-2">
              <Button variant="secondary" icon={RotateCcw} onClick={handleResetEven}>
                Reset to even
              </Button>
              <Button
                disabled={!isSumExact || !isDirty}
                onClick={handleApply}
              >
                Apply
              </Button>
            </div>
          </div>
        )}
      </div>
    </>
  );
}
