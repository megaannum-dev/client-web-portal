// Server component: mirrors page.tsx's header + accounts table.
import { Skeleton } from "@/components/ui/skeleton";

export default function AllocationReportSkeleton() {
  return (
    <div className="px-16 py-8">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div className="flex flex-col gap-2">
          <Skeleton className="h-8 w-56" />
          <Skeleton className="mt-2 h-4 w-96" />
        </div>
        <Skeleton className="h-9 w-40 rounded" />
      </div>
      <div className="overflow-hidden rounded-lg border border-outline-variant bg-surface-lowest shadow-card">
        {Array.from({ length: 6 }).map((_, i) => (
          <div key={i} className="grid grid-cols-6 items-center gap-4 border-t border-outline-variant px-4 py-3 first:border-t-0">
            {Array.from({ length: 6 }).map((_, j) => <Skeleton key={j} className="h-4 w-full" />)}
          </div>
        ))}
      </div>
    </div>
  );
}
