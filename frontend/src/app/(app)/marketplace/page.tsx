"use client";

import { Suspense, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Filter, Grid2X2, List, RotateCcw, Search, SlidersHorizontal } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { ListingCard } from "@/components/domain/listing-card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Tabs } from "@/components/ui/tabs";
import { Pagination } from "@/components/ui/pagination";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { StatusBadge } from "@/components/ui/badge";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useListingFilterMeta, useListings } from "@/lib/hooks/listings";
import { useCrops } from "@/lib/hooks/crops";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { useDebouncedValue } from "@/lib/hooks/helpers";
import { GRADES, NIGERIAN_STATES } from "@/lib/constants";
import { formatNaira, formatQuantity } from "@/lib/utils";
import type { QueryParams } from "@/lib/hooks/helpers";

const SORTS = [
  { value: "newest", label: "Newest first" },
  { value: "oldest", label: "Oldest first" },
  { value: "price_asc", label: "Price: low to high" },
  { value: "price_desc", label: "Price: high to low" },
  { value: "freshness", label: "Freshness" },
  { value: "quantity_desc", label: "Largest volume" },
  { value: "distance", label: "Nearest (needs coordinates)" },
];

function MarketplaceContent() {
  const params = useSearchParams();
  const [view, setView] = useState<"grid" | "table">("grid");
  const [showFilters, setShowFilters] = useState(false);
  const [page, setPage] = useState(1);
  const [q, setQ] = useState(params.get("q") ?? "");
  const [cropId, setCropId] = useState(params.get("crop_id") ?? "");
  const [state, setState] = useState(params.get("state") ?? "");
  const [lga, setLga] = useState("");
  const [grade, setGrade] = useState("");
  const [minPrice, setMinPrice] = useState("");
  const [maxPrice, setMaxPrice] = useState("");
  const [radiusKm, setRadiusKm] = useState("");
  const [availableBefore, setAvailableBefore] = useState("");
  const [sort, setSort] = useState("newest");

  const debouncedQ = useDebouncedValue(q);
  const meta = useListingFilterMeta();
  const crops = useCrops();

  const cropOptions = useMemo(() => {
    const fromMeta = meta.data?.crops;
    const fromCrops = itemsOf(crops.data);
    const list = fromMeta && fromMeta.length > 0 ? fromMeta : fromCrops;
    return list.map((crop) => ({ value: crop.id, label: crop.name }));
  }, [meta.data, crops.data]);

  const query: QueryParams = {
    q: debouncedQ || undefined,
    crop_id: cropId || undefined,
    state: state || undefined,
    lga: lga || undefined,
    grade: grade || undefined,
    min_price: minPrice || undefined,
    max_price: maxPrice || undefined,
    radius_km: radiusKm || undefined,
    available_before: availableBefore || undefined,
    sort,
    page,
    per_page: 12,
  };

  const listings = useListings(query);
  const rows = itemsOf(listings.data);
  const metaPage = metaOf(listings.data);

  function resetFilters() {
    setQ("");
    setCropId("");
    setState("");
    setLga("");
    setGrade("");
    setMinPrice("");
    setMaxPrice("");
    setRadiusKm("");
    setAvailableBefore("");
    setSort("newest");
    setPage(1);
  }

  const activeFilters = [q, cropId, state, lga, grade, minPrice, maxPrice, radiusKm, availableBefore].filter(Boolean).length;

  const filterForm = (
    <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
      <Input label="Search" placeholder="Crop, variety or reference" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} icon={<Search className="size-4" />} />
      <Select
        label="Crop"
        value={cropId}
        onChange={(e) => { setCropId(e.target.value); setPage(1); }}
        placeholder="All crops"
        options={cropOptions}
      />
      <Select label="State" value={state} onChange={(e) => { setState(e.target.value); setPage(1); }} placeholder="All states" options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
      <Input label="LGA" placeholder="e.g. Asa" value={lga} onChange={(e) => { setLga(e.target.value); setPage(1); }} />
      <Select label="Grade" value={grade} onChange={(e) => { setGrade(e.target.value); setPage(1); }} placeholder="Any grade" options={GRADES.map((g) => ({ value: g.value, label: g.label }))} />
      <Input label="Min price (₦)" type="number" min={0} inputMode="decimal" value={minPrice} onChange={(e) => { setMinPrice(e.target.value); setPage(1); }} />
      <Input label="Max price (₦)" type="number" min={0} inputMode="decimal" value={maxPrice} onChange={(e) => { setMaxPrice(e.target.value); setPage(1); }} />
      <Input label="Radius (km)" type="number" min={0} inputMode="numeric" value={radiusKm} onChange={(e) => { setRadiusKm(e.target.value); setPage(1); }} hint="Requires the API to resolve your location." />
      <Input label="Available before" type="date" value={availableBefore} onChange={(e) => { setAvailableBefore(e.target.value); setPage(1); }} />
      <Select label="Sort by" value={sort} onChange={(e) => setSort(e.target.value)} options={SORTS} />
      <div className="flex items-end">
        <Button variant="outline" onClick={resetFilters} fullWidth>
          <RotateCcw className="size-4" aria-hidden="true" /> Reset filters
        </Button>
      </div>
    </div>
  );

  const grid = listings.isLoading ? (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4" aria-busy="true">
      {Array.from({ length: 8 }).map((_, i) => (
        <Skeleton key={i} className="h-72 w-full" />
      ))}
    </div>
  ) : listings.isError ? (
    <ErrorState error={listings.error} onRetry={() => void listings.refetch()} title="Could not load listings" />
  ) : rows.length === 0 ? (
    <EmptyState
      title="No listings match these filters"
      description="Try widening the price range, removing the state filter, or searching a different crop."
      action={<Button variant="outline" onClick={resetFilters}>Clear filters</Button>}
    />
  ) : (
    <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
      {rows.map((listing) => (
        <ListingCard key={listing.id} listing={listing} />
      ))}
    </div>
  );

  const table = listings.isLoading ? (
    <Skeleton className="h-72 w-full" />
  ) : listings.isError ? (
    <ErrorState error={listings.error} onRetry={() => void listings.refetch()} />
  ) : rows.length === 0 ? (
    <EmptyState title="No listings match these filters" description="Adjust the filters to see more supply." />
  ) : (
    <TableWrap label="Marketplace listings">
      <THead>
        <TR>
          <TH>Crop</TH>
          <TH>Quantity</TH>
          <TH>Price</TH>
          <TH>Grade</TH>
          <TH>Location</TH>
          <TH>Status</TH>
          <TH><span className="sr-only">Open</span></TH>
        </TR>
      </THead>
      <TBody>
        {rows.map((listing) => (
          <TR key={listing.id}>
            <TD>
              <p className="font-semibold text-ink">{listing.crop_name}</p>
              <p className="text-xs text-muted">{listing.reference}</p>
            </TD>
            <TD>{formatQuantity(listing.quantity, listing.unit)}</TD>
            <TD>{formatNaira(listing.unit_price)}</TD>
            <TD>{listing.quality_grade ?? "—"}</TD>
            <TD>{listing.state ?? "—"}{listing.lga ? ` · ${listing.lga}` : ""}</TD>
            <TD><StatusBadge status={listing.status} /></TD>
            <TD>
              <Link href={`/marketplace/${listing.id}`} className="text-sm font-semibold text-primary hover:underline">
                View
              </Link>
            </TD>
          </TR>
        ))}
      </TBody>
    </TableWrap>
  );

  return (
    <>
      <PageHeader
        title="Marketplace"
        description="Live supply from verified and unverified farmers. Filters are applied by the API, not in the browser."
        actions={
          <>
            <Button variant="outline" onClick={() => setShowFilters((v) => !v)} aria-expanded={showFilters} aria-controls="marketplace-filters">
              <SlidersHorizontal className="size-4" aria-hidden="true" />
              {showFilters ? "Hide filters" : "Filters"}
              {activeFilters > 0 ? <span className="ml-1 rounded-full bg-primary px-1.5 text-xs text-white">{activeFilters}</span> : null}
            </Button>
            <Link href="/demand/new" className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 font-semibold text-primary-ink hover:bg-primary-hover">
              Post a request
            </Link>
          </>
        }
      />

      <div id="marketplace-filters" className="mb-5 rounded-xl border border-line bg-surface-elevated p-4">
        <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
          <p className="inline-flex items-center gap-1.5 text-sm font-semibold text-ink">
            <Filter className="size-4 text-primary" aria-hidden="true" />
            {activeFilters > 0 ? `${activeFilters} active filter${activeFilters === 1 ? "" : "s"}` : "No filters applied"}
          </p>
          <div className="flex items-center gap-1" role="group" aria-label="Result view">
            <button
              type="button"
              onClick={() => setView("grid")}
              aria-pressed={view === "grid"}
              className={`inline-flex min-h-9 items-center gap-1 rounded-lg border px-2.5 text-sm font-semibold ${view === "grid" ? "border-primary bg-forest-50 text-primary" : "border-line text-muted"}`}
            >
              <Grid2X2 className="size-4" aria-hidden="true" /> Grid
            </button>
            <button
              type="button"
              onClick={() => setView("table")}
              aria-pressed={view === "table"}
              className={`inline-flex min-h-9 items-center gap-1 rounded-lg border px-2.5 text-sm font-semibold ${view === "table" ? "border-primary bg-forest-50 text-primary" : "border-line text-muted"}`}
            >
              <List className="size-4" aria-hidden="true" /> Table
            </button>
          </div>
        </div>
        {showFilters ? filterForm : (
          <div className="grid gap-3 sm:grid-cols-[2fr_1fr_auto]">
            <Input label="Search" placeholder="Crop, variety or reference" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} icon={<Search className="size-4" />} />
            <Select label="Crop" value={cropId} onChange={(e) => { setCropId(e.target.value); setPage(1); }} placeholder="All crops" options={cropOptions} />
            <div className="flex items-end">
              <Button variant="outline" onClick={() => setShowFilters(true)} fullWidth>
                More filters
              </Button>
            </div>
          </div>
        )}
        {meta.isError ? (
          <p className="mt-2 text-xs text-muted">Filter metadata unavailable; crop options fall back to the crops endpoint.</p>
        ) : null}
      </div>

      <div aria-live="polite" className="mb-2 text-sm text-muted">
        {listings.isFetching && !listings.isLoading ? "Refreshing results…" : metaPage ? `${metaPage.total} listings found` : listings.isSuccess ? `${rows.length} listings` : ""}
      </div>

      <Tabs
        label="Marketplace result view"
        value={view}
        onChange={(id) => setView(id as "grid" | "table")}
        items={[
          { id: "grid", label: "Grid view", content: grid },
          { id: "table", label: "Table view", content: table },
        ]}
      />

      {metaPage ? (
        <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Listings" />
      ) : null}
    </>
  );
}

export default function MarketplacePage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <MarketplaceContent />
    </Suspense>
  );
}
