"use client";

import { Fragment, useState, type CSSProperties } from "react";
import { Check, ChevronDown, ChevronRight, ShieldAlert } from "@/lib/icons";
import type { AccountAllocationsDTO, AllocPairDTO } from "@/lib/mobo/allocations";

function qty(n: number | null) {
  return n == null ? "—" : n.toLocaleString("en-US");
}

function px(n: number | null) {
  return n == null
    ? "—"
    : n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 4 });
}

function usd(n: number | null) {
  return n == null
    ? "—"
    : n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function StatCard({ label, value, sub }: { label: string; value: number; sub: string }) {
  return (
    <div className="flex min-w-0 flex-col justify-between gap-3 rounded-[14px] border border-outline-variant bg-surface-lowest px-[18px] py-4 shadow-card">
      <span className="text-[11.5px] font-bold uppercase tracking-[0.05em] text-secondary">{label}</span>
      <span className="text-[30px] font-bold tabular-nums tracking-[-0.02em] text-on-surface">
        {value.toLocaleString("en-US")}
      </span>
      <span className="text-[12.5px] text-secondary">{sub}</span>
    </div>
  );
}

const BROKEN: CSSProperties = {
  background: "rgba(242,116,5,0.10)",
  color: "#8a4a03",
  fontWeight: 600,
  boxShadow: "inset 3px 0 0 #f27405",
};

function Leg({
  pair,
  source,
  quantity,
  avg,
  commission,
}: {
  pair: AllocPairDTO;
  source: string;
  quantity: number | null;
  avg: number | null;
  commission: number | null;
}) {
  return (
    <tr className="bg-surface-low text-[13px]">
      <td className="border-t border-outline-variant px-4 py-2.5 text-secondary">{source}</td>
      <td className="border-t border-outline-variant px-4 py-2.5">{pair.order_ref}</td>
      <td className="border-t border-outline-variant px-4 py-2.5">{pair.ib_account}</td>
      <td className="border-t border-outline-variant px-4 py-2.5">{pair.client_ref ?? "—"}</td>
      <td className="border-t border-outline-variant px-4 py-2.5">{pair.model_code ?? "—"}</td>
      <td className="border-t border-outline-variant px-4 py-2.5 text-right tabular-nums">{qty(quantity)}</td>
      <td className="border-t border-outline-variant px-4 py-2.5 text-right tabular-nums">{px(avg)}</td>
      <td className="border-t border-outline-variant px-4 py-2.5 text-right tabular-nums">{usd(commission)}</td>
    </tr>
  );
}

export function AllocationPanel({
  data,
  loading,
  error,
  dayLabel,
}: {
  data: AccountAllocationsDTO | null;
  loading: boolean;
  error: string | null;
  dayLabel: string;
}) {
  const [open, setOpen] = useState<string | null>(null);
  const pairs = data?.pairs ?? [];
  const breaks = data?.split_differs ?? 0;
  const clean = breaks === 0;

  return (
    <div>
      <div className="mb-[18px] grid grid-cols-[repeat(auto-fit,minmax(198px,1fr))] items-stretch gap-3.5">
        <div
          className="flex min-w-0 flex-col justify-between gap-3 rounded-[14px] bg-surface-lowest px-[18px] py-4 shadow-card"
          style={{ border: `1.5px solid ${clean ? "rgba(47,122,71,0.25)" : "rgba(242,116,5,0.35)"}` }}
        >
          <div className="flex items-center gap-2">
            <span className="inline-block h-[7px] w-[7px] rounded-full" style={{ background: clean ? "#16a34a" : "#ba1a1a" }} />
            <span className="text-[11.5px] font-bold uppercase tracking-[0.05em] text-secondary">Total Split Differs</span>
          </div>
          <div className="flex items-center gap-2.5">
            <span
              className="flex h-[34px] w-[34px] shrink-0 items-center justify-center rounded-full"
              style={{ background: clean ? "#e3f1e7" : "#f7ddd6", color: clean ? "#2f7a47" : "#93000a" }}
            >
              {clean ? <Check size={18} /> : <ShieldAlert size={18} />}
            </span>
            <div className="flex items-baseline gap-1.5">
              <span
                className="text-[44px] font-bold tabular-nums leading-none tracking-[-0.02em]"
                style={clean ? undefined : { color: "#93000a" }}
              >
                {data ? breaks : "—"}
              </span>
              <span className="text-[13px] font-semibold text-secondary">{clean ? "no breaks" : "pairs broken"}</span>
            </div>
          </div>
          <p className="text-[12.5px] text-secondary">
            {clean ? `No split breaks for ${dayLabel}.` : `${breaks} PC/IB pairs differ on quantity.`}
          </p>
        </div>
        <StatCard label="Number of Orders" value={data?.orders ?? 0} sub="distinct order refs" />
        <StatCard label="Total Quantity Filled" value={data?.quantity_filled ?? 0} sub="ALLOC shares, rounded down" />
        <StatCard label="Total Client Accounts" value={data?.client_accounts ?? 0} sub="accounts on this date" />
      </div>

      <div className="mb-[11px] flex flex-wrap items-center justify-between gap-2">
        <span className="text-[15px] font-bold text-on-surface">Account Allocation Reconciliation</span>
        <span className="text-[12.5px] text-secondary">one row per PC / IB pair · expand to compare</span>
      </div>

      <div className="overflow-hidden rounded-xl border border-outline-variant bg-surface-lowest shadow-card">
        <div className="overflow-x-auto">
          <table className="w-full min-w-[880px] border-collapse text-[13.5px]">
            <thead>
              <tr>
                {["", "Order ref", "IB account", "Client ref", "Model", "Quantity", "Avg price", "Commission USD"].map((h) => (
                  <th
                    key={h || "expand"}
                    className={`whitespace-nowrap bg-surface-low px-4 py-2.5 text-[10.5px] font-bold uppercase tracking-[0.05em] text-secondary ${h === "Quantity" || h === "Avg price" || h === "Commission USD" ? "text-right" : "text-left"}`}
                  >
                    {h}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {error && (
                <tr>
                  <td colSpan={8} className="px-4 py-8 text-center text-[13px] text-secondary">{error}</td>
                </tr>
              )}
              {!error && loading && (
                <tr>
                  <td colSpan={8} className="px-4 py-8 text-center text-[13px] text-secondary">Loading allocations…</td>
                </tr>
              )}
              {!error && !loading && pairs.length === 0 && (
                <tr>
                  <td colSpan={8} className="px-4 py-12 text-center text-[13px] text-secondary">
                    No allocation pairs for {dayLabel}.
                  </td>
                </tr>
              )}
              {pairs.map((pair) => {
                const key = `${pair.order_ref}|${pair.ib_account}`;
                const expanded = open === key;
                return (
                  <Fragment key={key}>
                    <tr
                      className="cursor-pointer"
                      style={pair.broken ? BROKEN : undefined}
                      onClick={() => setOpen(expanded ? null : key)}
                    >
                      <td className="border-t border-outline-variant px-4 py-3">
                        {expanded ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                      </td>
                      <td className="border-t border-outline-variant px-4 py-3">{pair.order_ref}</td>
                      <td className="border-t border-outline-variant px-4 py-3">{pair.ib_account}</td>
                      <td className="border-t border-outline-variant px-4 py-3">{pair.client_ref ?? "—"}</td>
                      <td className="border-t border-outline-variant px-4 py-3">{pair.model_code ?? "—"}</td>
                      <td className="border-t border-outline-variant px-4 py-3 text-right tabular-nums">{qty(pair.quantity)}</td>
                      <td className="border-t border-outline-variant px-4 py-3 text-right tabular-nums">{px(pair.avg_price)}</td>
                      <td className="border-t border-outline-variant px-4 py-3 text-right tabular-nums">{usd(pair.commission_usd)}</td>
                    </tr>
                    {expanded && (
                      <Leg pair={pair} source="PC" quantity={pair.pc_quantity} avg={null} commission={null} />
                    )}
                    {expanded && (
                      <Leg pair={pair} source="IB" quantity={pair.ib_quantity} avg={pair.avg_price} commission={pair.commission_usd} />
                    )}
                  </Fragment>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
