"use client";

/* ============================================================
   MOBO Trade Reconciliation — NESTED TRADE TREE + TABS
   Ported from the design handoff (mobo/mobo-app/MoboRecon.jsx).

   Tab 1 "Three-System Reconciliation" — an exception bento -> a
   segmented progress bar -> ONE spreadsheet of the day's trades,
   nested Trade -> Order -> Execution and expandable to any of the
   three levels.

   Tab 2 "Account Allocation Reconciliation" — split-differ cards and
   one expandable row per PC/IB pair.

   DATA: `GET /api/mobo/executions` via `useExecutions`. It returns a
   TREE (`trades`), not a row list: a Trade spans CRM + IB + Portfolio
   Commander (its key is account + descrpt + trade date + side) and the
   Orders beneath it stay system-scoped. `lib/mobo/executions.ts::
   mapExecutions` folds that into pre-formatted `ReconNode`s, so this
   page does no number or date formatting of its own.

   The reconciler annotates the tree in place: `breaks` names the fields
   a node disagrees on, and a record a system does NOT have is
   materialized as a `missing` placeholder with null economics so the
   gap renders where it belongs instead of being a number in a summary.

   A degraded source (e.g. IB unconfigured) still returns HTTP 200 with
   that source's rows simply absent, so `data.warnings` is surfaced as a
   notice above the table — otherwise a partial day would look identical
   to a complete one.

   The allocation tab reads `GET /api/mobo/account-allocations` for the
   same day as the executions view.
   ============================================================ */

import { useCallback, useMemo, useRef, useState } from "react";
import { Download, AlertCircle } from "@/lib/icons";
import { PageHeader } from "@/components/ui/PageHeader";
import { Button } from "@/components/ui/Button";
import { SegBar } from "@/components/mobo/Shared";
import { TabBar } from "@/components/mobo/TabBar";
import { DateControl } from "@/components/ui/DateControl";
import { AllocationPanel } from "@/components/mobo/recon/AllocationPanel";
import { ExceptionBento } from "@/components/mobo/recon/ExceptionBento";
import { ReconGrid } from "@/components/mobo/recon/ReconGrid";
import { useAccountAllocations } from "@/hooks/api/useAccountAllocations";
import { useExecutions } from "@/hooks/api/useExecutions";
import { fmtDayLabel, mapExecutions } from "@/lib/mobo/executions";
import TradeReconciliationSkeleton from "./Skeleton";

export default function TradeReconciliationPage() {
  const [day, setDay] = useState<string | undefined>(undefined);
  const { data, loading, error } = useExecutions(day);
  const allocDay = day ?? data?.day ?? undefined;
  const alloc = useAccountAllocations(allocDay);

  const [tab, setTab] = useState<"recon" | "settle">("recon");

  const trades = useMemo(() => mapExecutions(data), [data]);
  const dayLabel = fmtDayLabel(data?.day ?? null);
  // `data.days` is already "YYYY-MM-DD" — exactly what DateControl speaks — so
  // it maps straight through with no token bridging.
  const markedDates = useMemo(() => new Set(data?.days ?? []), [data?.days]);

  // The grid owns search/filter/sort/expansion, so only it knows what is on
  // screen. It hands the export closure up here; the header button fires it.
  const exportRef = useRef<(() => void) | null>(null);
  const [canExport, setCanExport] = useState(false);
  const onExportChange = useCallback((run: (() => void) | null) => {
    exportRef.current = run;
    setCanExport(run != null);
  }, []);

  // Break counts are per TRADE, and the rolled-up flags mean a trade still
  // reads as broken when only a nested fill disagrees.
  const brokenN = trades.filter((t) => t.hasBreak || t.hasMissing).length;
  const missingN = trades.filter((t) => t.hasMissing).length;
  const breakN = brokenN - missingN;
  const total = trades.length || 1;
  const bad = Math.round((missingN / total) * 100);
  const warn = Math.round((breakN / total) * 100);
  const ok = 100 - bad - warn; // absorbs the rounding so the bar always fills

  const splitDiffers = alloc.data?.split_differs ?? 0;

  if (loading && !data) return <TradeReconciliationSkeleton />;

  return (
    <div className="w-full">
      <div className="mb-5">
        <PageHeader
          title="Daily Trade Reconciliation"
          subtitle={`Three-system match · CRM ↔ IB ↔ Portfolio Commander · ${dayLabel}`}
          actions={
            <>
              <DateControl
                dateLabel={dayLabel}
                markedDates={markedDates}
                onPickDate={setDay}
                onPickRange={() => { /* range mode unused here — one day at a time */ }}
              />
              <Button
                variant="secondary"
                icon={Download}
                disabled={tab !== "recon" || !canExport}
                onClick={() => exportRef.current?.()}
              >
                Export
              </Button>
            </>
          }
        />
      </div>

      <TabBar
        tabs={[
          { key: "recon", label: "Three-System Reconciliation", badge: brokenN || undefined, tone: brokenN ? "warm" : "active" },
          { key: "settle", label: "Account Allocation Reconciliation", badge: splitDiffers || undefined, tone: splitDiffers ? "warm" : "active" },
        ]}
        active={tab}
        onChange={(k) => setTab(k as "recon" | "settle")}
      />

      {tab === "settle" ? (
        <AllocationPanel data={alloc.data} loading={alloc.loading} error={alloc.error} dayLabel={dayLabel} />
      ) : (
        <>
          <ExceptionBento trades={trades} dayLabel={dayLabel} />

          <SegBar ok={ok} warn={warn} bad={bad} />

          {!!data?.warnings.length && (
            <div
              className="mt-[18px] flex items-center gap-2 rounded-lg border-[1.5px] px-4 py-2.5 text-[13px]"
              style={{ background: "#fff3e8", borderColor: "rgba(153,71,0,0.2)", color: "#994700" }}
            >
              <AlertCircle size={15} strokeWidth={2} />
              <span>{data.warnings.join(" · ")}</span>
            </div>
          )}

          <div className="mt-[22px]">
            <div className="mb-[11px] flex flex-wrap items-center justify-between gap-2">
              <span className="text-[15px] font-bold text-on-surface">
                {brokenN ? "Unreconciled records" : "Daily records"}
              </span>
              <span className="text-[12.5px] text-secondary">
                every trade from CRM, IB, and Portfolio Commander for {dayLabel} · expand to orders and fills
              </span>
            </div>
            <ReconGrid
              trades={trades}
              day={data?.day ?? null}
              error={error}
              loading={loading}
              onExportChange={onExportChange}
            />
          </div>
        </>
      )}
    </div>
  );
}
