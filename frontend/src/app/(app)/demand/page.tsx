"use client";

import { useMemo, useState } from "react";
import Link from "next/link";
import { FilePlus2, Filter, Search } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { DemandCard } from "@/components/domain/demand-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { useDemandSummary, useDemands } from "@/lib/hooks/demand";
import { useCrops } from "@/lib/hooks/crops";
import { useDebouncedValue } from "@/lib/hooks/helpers";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { NIGERIAN_STATES } from "@/lib/constants";
import { formatNumber, formatQuantity } from "@/lib/utils";

const STATUSES = [
  { value: "open", label: "Open" },
  { value: "matched", label: "Matched" },
  { value: "fulfilled", label: "Fulfilled" },
  { value: "expired", label: "Expired" },
  { value: "cancelled", label: "Cancelled" },
];

export default function DemandBoardPage() {
  const [q, setQ] = useState("");
  const [cropId, setCropId] = useState("");
  const [state, setState] = useState("");
  const [status, setStatus] = useState("open");
  const [page, setPage] = useState(1);
  const debouncedQ = useDebouncedValue(q);

  const crops = useCrops();
  const cropOptions = useMemo(
    () => itemsOf(crops.data).map((crop) => ({ value: crop.id, label: crop.name })),
    [crops.data],
  );

  const params = {
    q: debouncedQ || undefined,
    crop_id: cropId || undefined,
    state: state || undefined,
    status: status || undefined,
    page,
    per_page: 12,
  };
  const demands = useDemands(params);
  const summary = useDemandSummary({ state: state || undefined });
  const rows = itemsOf(demands.data);
  const metaPage = metaOf(demands.data);

  return (
    <>
      <PageHeader
        title="Demand board"
        description="What buyers are actively looking for. Open a request to see its ranked matches and quotes."
        actions={
          <Link href="/demand/new" className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 font-semibold text-primary-ink hover:bg-primary-hover">
            <FilePlus2 className="size-4" aria-hidden="true" /> New demand
          </Link>
        }
      />

      <div className="grid gap-4 lg:grid-cols-[1fr_20rem]">
        <div>
          <div className="mb-4 rounded-xl border border-line bg-surface-elevated p-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Input label="Search" placeholder="Crop or reference" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} icon={<Search className="size-4" />} />
              <Select label="Crop" value={cropId} onChange={(e) => { setCropId(e.target.value); setPage(1); }} placeholder="All crops" options={cropOptions} />
              <Select label="State" value={state} onChange={(e) => { setState(e.target.value); setPage(1); }} placeholder="All states" options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
              <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} options={STATUSES} />
            </div>
          </div>

          <div aria-live="polite" className="mb-2 text-sm text-muted">
            {demands.isFetching && !demands.isLoading ? "Refreshing…" : metaPage ? `${metaPage.total} request${metaPage.total === 1 ? "" : "s"}` : ""}
          </div>

          {demands.isLoading ? (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3" aria-busy="true">
              {Array.from({ length: 6 }).map((_, i) => (
                <Skeleton key={i} className="h-56" />
              ))}
            </div>
          ) : demands.isError ? (
            <ErrorState error={demands.error} onRetry={() => void demands.refetch()} />
          ) : rows.length === 0 ? (
            <EmptyState
              title="No demand matches"
              description="No buyer requests match these filters. Try a different crop or clear the status filter."
              action={<Button variant="outline" onClick={() => { setQ(""); setCropId(""); setState(""); setStatus(""); }}>Clear filters</Button>}
            />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {rows.map((demand) => (
                <DemandCard key={demand.id} demand={demand} />
              ))}
            </div>
          )}

          {metaPage ? (
            <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Demand requests" />
          ) : null}
        </div>

        <aside>
          <Card>
            <CardHeader title="Open demand summary" description="Aggregated by the API." />
            <CardContent>
              {summary.isLoading ? (
                <Skeleton className="h-40 w-full" />
              ) : summary.isError ? (
                <ErrorState error={summary.error} onRetry={() => void summary.refetch()} compact title="Summary unavailable" />
              ) : (
                <>
                  <p className="text-sm text-muted">
                    Total open: <strong className="text-ink">{summary.data?.total_open ?? "—"}</strong>
                  </p>
                  <p className="text-sm text-muted">
                    Volume requested: <strong className="text-ink">{formatNumber(summary.data?.total_open_kg ?? 0, 0)} kg</strong>
                  </p>
                  <ul className="mt-3 space-y-2">
                    {(summary.data?.by_crop ?? []).slice(0, 6).map((row, index) => (
                      <li key={`${row.crop_id ?? index}`} className="flex items-center justify-between gap-2 border-b border-line pb-1.5 text-sm last:border-0">
                        <button
                          type="button"
                          className="truncate text-left font-medium text-primary hover:underline"
                          onClick={() => { setCropId(row.crop_id ?? ""); setPage(1); }}
                        >
                          {row.crop_name ?? row.crop_id ?? "Crop"}
                        </button>
                        <span className="shrink-0 text-muted">{formatQuantity(row.quantity_kg, "kg")}</span>
                      </li>
                    ))}
                  </ul>
                  {(summary.data?.by_crop ?? []).length === 0 ? (
                    <p className="mt-2 inline-flex items-center gap-1.5 text-sm text-muted">
                      <Filter className="size-4" aria-hidden="true" /> No aggregation returned.
                    </p>
                  ) : null}
                </>
              )}
            </CardContent>
          </Card>
        </aside>
      </div>
    </>
  );
}
