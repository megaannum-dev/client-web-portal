"use client";

import { useState } from "react";
import { toast } from "sonner";
import { Check, Lock, TriangleAlert } from "@/lib/icons";
import { Button } from "@/components/ui/Button";
import { Modal } from "@/components/pm/Shared";
import { type AllocationView } from "@/lib/pm/allocation";
import { fmtMoney } from "@/lib/pm/format";
import type { MismatchedCell } from "@/lib/pm/types";

/* ============================================================
   CONFIRM MODAL  (irreversible until next period) — F3 Modal shell
   Stays open and raises the error as a toast when confirming fails (D23).
   ============================================================ */
export function ConfirmModal({
  data,
  period,
  mismatchedCells = [],
  onSelectCell,
  onClose,
  onConfirm,
}: {
  data: AllocationView;
  period: string;
  mismatchedCells?: MismatchedCell[];
  onSelectCell?: (cid: string, mid: string) => void;
  onClose: () => void;
  /** Resolves with the outcome; the parent closes the modal on success. */
  onConfirm: () => Promise<{ success: boolean; error?: string }>;
}) {
  const [busy, setBusy] = useState(false);
  const blocked = mismatchedCells.length > 0;

  const close = () => { if (!busy) onClose(); };

  const submit = async () => {
    if (busy || blocked) return;
    setBusy(true);
    const r = await onConfirm();
    setBusy(false);
    if (!r.success) toast.error(r.error || "Failed to confirm the allocation. Please try again.");
  };

  return (
    <Modal
      title={`Confirm ${period} allocation?`}
      subtitle="Confirming freezes the matrix for the period so trading can open."
      onClose={close}
      width={470}
      centered
      footer={
        <>
          <Button variant="secondary" onClick={close} disabled={busy} className="ml-auto">Cancel</Button>
          <Button icon={Check} onClick={() => void submit()} disabled={busy || blocked}>
            {busy ? "Confirming…" : "Confirm allocation"}
          </Button>
        </>
      }
    >
      <div className="flex gap-[13px]">
        <span className="flex h-[42px] w-[42px] flex-none items-center justify-center rounded-[11px] bg-primary-fixed text-primary">
          <Lock size={20} strokeWidth={1.75} />
        </span>
        <div className="text-[13.5px] leading-[1.6] text-secondary">
          <b className="text-on-surface">{data.count()} allocations</b> across {data.liveModels.length} live models are ready to confirm.
        </div>
      </div>
      <div
        className="mt-3.5 flex items-start gap-[9px] rounded-[10px] border px-[13px] py-[11px] text-[12.5px] font-semibold leading-[1.55]"
        style={{ color: "#9a5b00", background: "#fff6e6", borderColor: "#ffe2b0" }}
      >
        <TriangleAlert size={15} strokeWidth={2} className="mt-px flex-none" />
        <span>This can’t be undone. The matrix stays frozen until the next allocation period opens.</span>
      </div>
      {blocked && (
        <div className="mt-3.5 rounded-[10px] border border-red-200 bg-red-50 px-[13px] py-[11px] text-[12.5px] text-red-800">
          <div className="font-bold">
            Re-split required before confirming ({mismatchedCells.length}):
          </div>
          <ul className="mt-1.5 flex flex-col gap-1">
            {mismatchedCells.map((cell) => (
              <li key={`${cell.cid}-${cell.mid}`}>
                <button
                  type="button"
                  onClick={() => onSelectCell?.(cell.cid, cell.mid)}
                  className="cursor-pointer text-left font-semibold underline decoration-red-400 underline-offset-2 hover:text-red-950"
                >
                  {cell.clientName} × {cell.modelName} — {fmtMoney(cell.current)} / {fmtMoney(cell.expected)}
                </button>
              </li>
            ))}
          </ul>
        </div>
      )}
    </Modal>
  );
}
