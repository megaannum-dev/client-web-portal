"use client";

import { Pencil, Copy } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Fact, Ticks } from "@/components/pm/Shared";
import { fmtMoney } from "@/lib/pm/format";
import { formatFeePercent } from "@/lib/fee";
import type { Model } from "@/lib/pm/types";
import { BookChips } from "./BookChips";

/* ============================================================
   SLIDE-IN DETAIL — Overview tab
   ============================================================ */
export function OverviewTab({
  m, onEdit, onDuplicate, onOpenSymbols, canEdit,
}: {
  m: Model;
  onEdit: (id: string) => void;
  onDuplicate: (id: string) => void;
  onOpenSymbols: () => void;
  canEdit: boolean;
}) {
  return (
    <>
      <div className="grid grid-cols-2 gap-[11px]">
        <Fact label="Model size" value={fmtMoney(m.size)} />
        <Fact label="Master IB Account" value={m.master_ib_account ?? "—"} />
        <Fact label="Books" value={<BookChips value={m.required_books} />} span />
        <Fact label="Contract code" value={m.code ?? "—"} />
        <Fact label="Permissions" value={m.permissions?.length ? m.permissions.map((p) => p[0].toUpperCase() + p.slice(1)).join(", ") : "—"} />
        <Fact label="Mgmt Fee" value={m.mgmt_fee != null ? formatFeePercent(m.mgmt_fee) : formatFeePercent(0.02)} />
        <Fact label="Incentive Fee" value={m.incentive_fee != null ? formatFeePercent(m.incentive_fee) : formatFeePercent(0.2)} />
        <Fact label="Category" value={m.category.length > 0 ? <Ticks symbols={m.category} /> : "—"} />
        <div className="rounded-[10px] bg-surface-low px-[13px] py-[11px]">
          <div className="flex items-center justify-between">
            <div className="text-[10.5px] font-bold uppercase tracking-[0.05em] text-secondary">Symbols</div>
            <button
              type="button"
              onClick={onOpenSymbols}
              className="cursor-pointer border-none bg-transparent p-0 text-[12px] font-bold text-primary"
            >
              View All &rarr;
            </button>
          </div>
          <div className="mt-2"><Ticks symbols={m.symbols} /></div>
        </div>
        {m.description && <Fact label="Description" value={m.description} span />}
        {m.underlyings && <Fact label="Traded Underlyings" value={m.underlyings} span />}
        {m.risk && <Fact label="Leverage and Risk" value={m.risk} span />}
        {m.liquidity && <Fact label="Liquidity" value={m.liquidity} />}
        {m.reporting && <Fact label="Reporting" value={m.reporting} />}
        {m.nav_perf && <Fact label="NAV and Performance" value={m.nav_perf} />}
        {m.subscription_redemption && <Fact label="Allotment & Redemption Process" value={m.subscription_redemption} />}
      </div>
      {canEdit && (
        <div className="mt-4 flex gap-2">
          <Button variant="secondary" icon={Pencil} onClick={() => onEdit(m.id)}>Edit model</Button>
          <Button variant="secondary" icon={Copy} onClick={() => onDuplicate(m.id)}>Duplicate</Button>
        </div>
      )}
    </>
  );
}
