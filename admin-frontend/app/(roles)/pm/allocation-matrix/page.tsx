"use client";

// MegaCRM — PM · Allocation Matrix. Data flows only through useAllocation().
import { useEffect, useMemo, useState } from "react";
import { Check, Eye, History, TriangleAlert } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { useAllocation } from "@/hooks/api/useAllocation";
import type { DraftDistributions, MismatchedCell } from "@/lib/pm/types";
import { StatStrip } from "@/components/pm/allocation-matrix/StatStrip";
import { PeriodPicker } from "@/components/pm/allocation-matrix/PeriodPicker";
import { HowToRead } from "@/components/pm/allocation-matrix/HowToRead";
import { SopInfo } from "@/components/pm/allocation-matrix/SopInfo";
import { Matrix } from "@/components/pm/allocation-matrix/Matrix";
import { DetailPanel } from "@/components/pm/allocation-matrix/DetailPanel";
import { ConfirmModal } from "@/components/pm/allocation-matrix/ConfirmModal";
import { EmptyPeriod } from "@/components/pm/allocation-matrix/EmptyPeriod";
import { useCanEdit } from "@/hooks/usePageAccess";
import AllocationMatrixSkeleton from "./Skeleton";

interface Coord { cid: string; mid: string }

export default function AllocationMatrixPage() {
  const [periodLabel, setPeriodLabel] = useState<string | undefined>(undefined);
  const { data, loading, refetch, confirmPeriod } = useAllocation(periodLabel);
  // Default follows the latest period, not the open one (see periods[0]).
  const LATEST = data?.periods[0]?.label ?? "";
  const OPEN = data?.openPeriod ?? "";
  const period = periodLabel ?? LATEST;
  const view = "units";
  const [open, setOpen] = useState<Coord | null>(null);
  const [confirmModal, setConfirmModal] = useState(false);
  const [justConfirmed, setJustConfirmed] = useState(false);
  const [draftSplits, setDraftSplits] = useState<DraftDistributions>({});
  const selectedStatus = data?.periods.find((p) => p.label === period)?.status;
  const confirmed = selectedStatus === "confirmed" || justConfirmed;
  const historical = !!OPEN && period !== OPEN;
  const isOpen = !historical && !confirmed;
  const canEdit = useCanEdit("pm.allocation-matrix");

  useEffect(() => {
    setDraftSplits({});
  }, [OPEN]);

  useEffect(() => {
    if (Object.keys(draftSplits).length === 0) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = "";
    };
    window.addEventListener("beforeunload", onBeforeUnload);
    return () => window.removeEventListener("beforeunload", onBeforeUnload);
  }, [draftSplits]);

  const mismatchedCells: MismatchedCell[] = useMemo(() => {
    if (!data || !isOpen) return [];
    const list: MismatchedCell[] = [];
    for (const c of data.clients) {
      for (const m of data.liveModels) {
        const cell = data.cell(c.id, m.id);
        if (!cell || cell.units <= 0 || !cell.mismatch) continue;
        const expected = Math.round(data.cellFund(c.id, m.id));
        const key = `${c.id}-${m.id}`;
        const draft = draftSplits[key];
        if (draft) {
          const allPresent = cell.accounts.every(
            (a) => typeof draft[a.book] === "number" && Number.isInteger(draft[a.book]) && (draft[a.book] as number) >= 0,
          );
          const draftSum = cell.accounts.reduce((s, a) => s + (draft[a.book] ?? 0), 0);
          if (allPresent && draftSum === expected) continue;
        }
        const current = cell.accounts.reduce((s, a) => s + (a.capital ?? 0), 0);
        list.push({
          cid: c.id,
          mid: m.id,
          clientName: c.name,
          modelName: m.name,
          expected,
          current,
        });
      }
    }
    return list;
  }, [data, isOpen, draftSplits]);

  // Closes the modal only on success; on failure the modal stays open and shows the error (D23).
  const handleConfirm = async (): Promise<{ success: boolean; error?: string }> => {
    const openPeriodObj = data?.periods.find((p) => p.status === "open");
    if (!openPeriodObj?.id) return { success: false, error: "There is no open allocation period to confirm." };
    const payload = Object.keys(draftSplits).length > 0 ? draftSplits : undefined;
    const r = await confirmPeriod(openPeriodObj.id, payload);
    if (r.success) {
      setDraftSplits({});
      setPeriodLabel(openPeriodObj.label);
      setConfirmModal(false);
      setJustConfirmed(true);
    }
    return r;
  };

  if (loading && !data) return <AllocationMatrixSkeleton />;
  if (!data) return (
    <div className="px-16 py-8">
      <h1 className="text-[28px] font-semibold tracking-[-0.01em] text-on-surface">Client Allocation Matrix</h1>
      <div className="mt-8"><EmptyPeriod onRetry={refetch} /></div>
    </div>
  );

  return (
    <div className="relative -mx-16 -my-8 min-h-[calc(100vh_-_64px)]">
      <div className="px-16 py-8">
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <h1 className="text-[28px] font-semibold tracking-[-0.01em] text-on-surface">Client Allocation Matrix</h1>
            <div className="mt-2 flex flex-wrap items-center gap-3">
              <PeriodPicker view={data} period={period} onPick={setPeriodLabel} />
              <p className="text-[15px] text-secondary">
                {historical || confirmed ? "Historical · read-only" : "Pre-trade allocation · review & confirm"} · {data.clients.length} clients · {data.liveModels.length} live models
              </p>
            </div>
          </div>
          <div className="flex items-center gap-3">
            <SopInfo />
            {/* <ViewToggle view={view} onView={setView} /> */}
            {historical ? (
              <Button variant="secondary" icon={Eye} disabled>Read-only preview</Button>
            ) : confirmed ? (
              <Button variant="secondary" icon={Check} disabled>Confirmed · read-only</Button>
            ) : canEdit ? (
              /* View/Edit Gate Function */
              <Button icon={Check} onClick={() => setConfirmModal(true)}>Confirm allocation</Button>
            ) : (
              <Button variant="secondary" icon={Eye} disabled>View only</Button>
            )}
          </div>
        </div>
        <StatStrip view={data} period={period} />
        {historical && (
          <div className="mb-[18px] flex items-start gap-3 rounded-md border border-outline-variant bg-surface-low px-4 py-[13px]">
            <span className="mt-px flex flex-none text-secondary"><History size={18} strokeWidth={2} /></span>
            <div className="flex-1"><div className="text-[13.5px] font-bold text-on-surface">Previewing {period} · historical</div><div className="mt-0.5 text-[12.5px] text-secondary">Switch back to {OPEN} to edit the open allocation.</div></div>
          </div>
        )}
        {confirmed && !historical && (
          <div className="mb-[18px] flex items-start gap-3 rounded-md border px-4 py-[13px]" style={{ background: "#fff6e6", borderColor: "#ffe2b0" }}>
            <span className="mt-px flex flex-none" style={{ color: "#9a5b00" }}><Check size={18} strokeWidth={2} /></span>
            <div className="flex-1"><div className="text-[13.5px] font-bold text-on-surface">{period} allocation is confirmed</div><div className="mt-0.5 text-[12.5px]" style={{ color: "#9a5b00" }}>The matrix is frozen so trading can open.</div></div>
          </div>
        )}
        {isOpen && mismatchedCells.length > 0 && (
          <div className="mb-[18px] flex items-start gap-3 rounded-md border px-4 py-[13px]" style={{ background: "#fff6e6", borderColor: "#ffe2b0" }}>
            <span className="mt-px flex flex-none" style={{ color: "#9a5b00" }}><TriangleAlert size={18} strokeWidth={2} /></span>
            <div className="flex-1">
              <div className="text-[13.5px] font-bold text-on-surface">
                {mismatchedCells.length} {mismatchedCells.length === 1 ? "allocation requires" : "allocations require"} re-splitting
              </div>
              <div className="mt-0.5 text-[12.5px]" style={{ color: "#9a5b00" }}>
                Account Fund changed since the last confirmed snapshot. Update highlighted cells before confirming the period.
              </div>
            </div>
          </div>
        )}
        <Matrix
          data={data}
          view={view}
          isOpen={isOpen}
          draftSplits={draftSplits}
          onOpen={(cid, mid) => setOpen({ cid, mid })}
        />
        <HowToRead view={view} />
      </div>
      {open && (
        <DetailPanel
          key={`${open.cid}-${open.mid}`}
          data={data}
          period={period}
          cid={open.cid}
          mid={open.mid}
          isOpen={isOpen}
          canEdit={canEdit}
          draftSplit={draftSplits[`${open.cid}-${open.mid}`]}
          onSaveSplit={(split) => {
            const key = `${open.cid}-${open.mid}`;
            setDraftSplits((prev) => ({ ...prev, [key]: split }));
          }}
          onClearSplit={() => {
            const key = `${open.cid}-${open.mid}`;
            setDraftSplits((prev) => {
              const next = { ...prev };
              delete next[key];
              return next;
            });
          }}
          onClose={() => setOpen(null)}
        />
      )}
      {canEdit && confirmModal && (
        <ConfirmModal
          data={data}
          period={OPEN}
          mismatchedCells={mismatchedCells}
          onSelectCell={(cid, mid) => {
            setConfirmModal(false);
            setOpen({ cid, mid });
          }}
          onClose={() => setConfirmModal(false)}
          onConfirm={handleConfirm}
        />
      )}
    </div>
  );
}
