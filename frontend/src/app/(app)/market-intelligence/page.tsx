"use client";

import { useMemo, useState } from "react";
import { Info, MapPinned, TrendingUp } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { ProvenanceBadges } from "@/components/domain/source-badges";
import { ChartFrame } from "@/components/charts/chart-frame";
import { LineTrendChart } from "@/components/charts/line-trend-chart";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Select } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Skeleton, SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useMarketComparison, useMarketPrices, useMarketRecommendation, useMarketSources, useMarketStaleness, useMarketTrend } from "@/lib/hooks/market";
import { useCrops } from "@/lib/hooks/crops";
import { itemsOf } from "@/lib/api/collection";
import { NIGERIAN_STATES } from "@/lib/constants";
import { formatDate, formatNaira, formatNumber, formatPercent, relativeTime } from "@/lib/utils";

export default function MarketIntelligencePage() {
  const [cropId, setCropId] = useState("");
  const [state, setState] = useState("Kwara");
  const [grade, setGrade] = useState("");
  const [maxAge, setMaxAge] = useState("72");

  const crops = useCrops();
  const cropOptions = useMemo(() => itemsOf(crops.data).map((c) => ({ value: c.id, label: c.name })), [crops.data]);
  const selectedCropName = cropOptions.find((c) => c.value === cropId)?.label;

  const prices = useMarketPrices({ crop_id: cropId || undefined, state: state || undefined, max_age_hours: maxAge || undefined, per_page: 20 });
  const trend = useMarketTrend(cropId || null, 30, { state: state || undefined });
  const comparison = useMarketComparison({ crop_id: cropId, state }, Boolean(cropId));
  const recommendation = useMarketRecommendation({ crop_id: cropId, state, grade: grade || undefined }, Boolean(cropId));
  const sources = useMarketSources();
  const staleness = useMarketStaleness({ crop_id: cropId || undefined, state: state || undefined });

  const priceRows = itemsOf(prices.data);
  const trendPoints = Array.isArray(trend.data) ? trend.data : trend.data?.points ?? trend.data?.series ?? [];
  const chartData = trendPoints
    .map((point) => {
      const value = point.price ?? point.price_per_unit ?? 0;
      const labelSource = point.date ?? point.observed_at;
      return { label: labelSource ? formatDate(labelSource) : "—", value, secondary: point.confidence ?? null };
    })
    .filter((point) => point.value > 0)
    .reverse();

  const rec = recommendation.data;

  return (
    <>
      <PageHeader
        title="Market intelligence"
        description="Prices with a source, an observation time and a confidence score. Stale and demo observations are labelled, never hidden."
        actions={<Badge tone="outline">Threshold {maxAge || "72"}h</Badge>}
      />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-5">
          <Select label="Crop" value={cropId} onChange={(e) => setCropId(e.target.value)} placeholder="All crops" options={cropOptions} />
          <Select label="State" value={state} onChange={(e) => setState(e.target.value)} placeholder="All states" options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
          <Select label="Grade" value={grade} onChange={(e) => setGrade(e.target.value)} placeholder="Any grade" options={["A", "B", "C", "D"].map((g) => ({ value: g, label: `Grade ${g}` }))} />
          <Input label="Max age (hours)" type="number" min={1} value={maxAge} onChange={(e) => setMaxAge(e.target.value)} />
          <div className="flex items-end">
            <p className="w-full rounded-lg border border-dashed border-line px-3 py-2 text-xs text-muted">
              Pick a crop to unlock the comparison, trend and recommendation panels.
            </p>
          </div>
        </CardContent>
      </Card>

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <Card>
            <CardHeader title="Observed prices" description="Each row is one observation, not a blended average." />
            <CardContent>
              {prices.isLoading ? (
                <SkeletonTable rows={6} cols={5} />
              ) : prices.isError ? (
                <ErrorState error={prices.error} onRetry={() => void prices.refetch()} />
              ) : priceRows.length === 0 ? (
                <EmptyState title="No observations" description="No price observations match these filters. Try widening the max age or removing the state filter." />
              ) : (
                <TableWrap label="Market prices">
                  <THead>
                    <TR><TH>Crop</TH><TH>Market</TH><TH>Price</TH><TH>Source / time</TH><TH>Flags</TH></TR>
                  </THead>
                  <TBody>
                    {priceRows.map((price, index) => (
                      <TR key={price.id ?? `${price.crop_id}-${price.market_name}-${index}`}>
                        <TD>
                          <p className="font-semibold text-ink">{price.crop_name}</p>
                          <p className="text-xs text-muted">{price.state}{price.lga ? ` · ${price.lga}` : ""}</p>
                        </TD>
                        <TD>{price.market_name}</TD>
                        <TD>
                          <p className="font-semibold">{formatNaira(price.price_per_unit)}</p>
                          <p className="text-xs text-muted">per {price.unit.replace(/_/g, " ")}{price.min_price || price.max_price ? ` · range ${formatNaira(price.min_price)}–${formatNaira(price.max_price)}` : ""}</p>
                        </TD>
                        <TD>
                          <p className="max-w-56 truncate text-sm" title={price.source}>{price.source}</p>
                          <p className="text-xs text-muted">{relativeTime(price.observed_at)}</p>
                        </TD>
                        <TD>
                          <ProvenanceBadges
                            source={undefined}
                            observedAt={undefined}
                            confidence={price.confidence}
                            isDemo={price.is_demo}
                            stale={price.stale}
                          />
                        </TD>
                      </TR>
                    ))}
                  </TBody>
                </TableWrap>
              )}
            </CardContent>
          </Card>

          <ChartFrame
            title={selectedCropName ? `${selectedCropName} price trend` : "Price trend"}
            description={selectedCropName ? "Last 30 days of observations; confidence is plotted as a dashed secondary series." : "Choose a crop to load its trend."}
            empty={chartData.length === 0}
          >
            <LineTrendChart data={chartData} valueLabel="Price (₦)" secondaryLabel="Confidence" unit="₦" />
          </ChartFrame>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader title="Recommendation" description="Provenance and confidence included." />
            <CardContent>
              {!cropId ? (
                <p className="text-sm text-muted">Choose a crop to load a recommendation.</p>
              ) : recommendation.isLoading ? (
                <Skeleton className="h-36 w-full" />
              ) : recommendation.isError ? (
                <ErrorState error={recommendation.error} onRetry={() => void recommendation.refetch()} compact title="No recommendation" />
              ) : rec ? (
                <div className="space-y-3">
                  <div>
                    <p className="text-xs uppercase tracking-wide text-muted">Recommended price</p>
                    <p className="font-display text-3xl font-semibold text-ink">{formatNaira(rec.recommended_price)}</p>
                    <p className="text-xs text-muted">
                      Floor {formatNaira(rec.price_floor)} · Ceiling {formatNaira(rec.price_ceiling)}
                      {rec.unit ? ` · per ${rec.unit.replace(/_/g, " ")}` : ""}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-1.5">
                    {rec.action ? <Badge tone="info">{rec.action.replace(/_/g, " ")}</Badge> : null}
                    {typeof rec.confidence === "number" ? <Badge tone={rec.confidence >= 0.7 ? "success" : "warning"}>Confidence {formatPercent(rec.confidence)}</Badge> : null}
                    {rec.is_demo ? <Badge tone="outline" className="border-dashed">Demo data</Badge> : null}
                  </div>
                  {rec.rationale ? <p className="text-sm text-muted">{rec.rationale}</p> : null}
                  {rec.observed_at ? <p className="text-xs text-muted">Based on observations up to {relativeTime(rec.observed_at)}</p> : null}
                  {rec.sources?.length ? (
                    <div>
                      <p className="text-xs font-semibold uppercase tracking-wide text-muted">Sources</p>
                      <ul className="mt-1 space-y-0.5 text-xs text-muted">
                        {rec.sources.map((source) => <li key={source}>{source}</li>)}
                      </ul>
                    </div>
                  ) : null}
                </div>
              ) : (
                <EmptyState title="No recommendation" description="The recommendation endpoint returned an empty payload." />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Market comparison" description="Best and worst observed market." />
            <CardContent>
              {!cropId ? (
                <p className="text-sm text-muted">Choose a crop to compare markets.</p>
              ) : comparison.isLoading ? (
                <Skeleton className="h-32 w-full" />
              ) : comparison.isError ? (
                <ErrorState error={comparison.error} onRetry={() => void comparison.refetch()} compact title="Comparison unavailable" />
              ) : comparison.data ? (
                <div className="space-y-3">
                  <div className="grid grid-cols-2 gap-2">
                    <div className="rounded-lg border border-forest-200 bg-forest-50 p-2">
                      <p className="text-xs text-muted">Best market</p>
                      <p className="text-sm font-semibold text-ink">{comparison.data.best?.market_name ?? comparison.data.best?.market ?? "—"}</p>
                      <p className="text-sm">{formatNaira(comparison.data.best?.price_per_unit ?? comparison.data.best?.price)}</p>
                    </div>
                    <div className="rounded-lg border border-amber-200 bg-warning-soft p-2">
                      <p className="text-xs text-muted">Worst market</p>
                      <p className="text-sm font-semibold text-ink">{comparison.data.worst?.market_name ?? comparison.data.worst?.market ?? "—"}</p>
                      <p className="text-sm">{formatNaira(comparison.data.worst?.price_per_unit ?? comparison.data.worst?.price)}</p>
                    </div>
                  </div>
                  <p className="text-sm text-muted">
                    Spread: <strong className="text-ink">{formatNaira(comparison.data.spread)}</strong>
                    {comparison.data.spread_pct !== null && comparison.data.spread_pct !== undefined ? ` (${formatNumber(comparison.data.spread_pct, 1)}%)` : ""}
                  </p>
                  <ul className="space-y-1">
                    {(comparison.data.markets ?? []).map((row, index) => (
                      <li key={`${row.market_name ?? row.market ?? index}`} className="flex items-center justify-between gap-2 border-b border-line py-1 text-sm last:border-0">
                        <span className="inline-flex items-center gap-1 text-muted">
                          <MapPinned className="size-3.5" aria-hidden="true" /> {row.market_name ?? row.market ?? "Market"}
                        </span>
                        <span className="font-medium">{formatNaira(row.price_per_unit ?? row.price)}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : (
                <EmptyState title="No comparison" description="No market comparison returned for this crop and state." />
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Sources" description="Where the observations come from." />
          <CardContent>
            {sources.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : sources.isError ? (
              <ErrorState error={sources.error} onRetry={() => void sources.refetch()} compact title="Sources unavailable" />
            ) : itemsOf(sources.data).length === 0 ? (
              <EmptyState title="No sources" description="The sources endpoint returned no rows." />
            ) : (
              <ul className="space-y-2">
                {itemsOf(sources.data).map((source, index) => (
                  <li key={`${source.source ?? source.name ?? index}`} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
                    <div>
                      <p className="text-sm font-semibold text-ink">{source.name ?? source.source ?? "Source"}</p>
                      <p className="text-xs text-muted">
                        {source.observations !== undefined ? `${formatNumber(source.observations)} observations` : ""}
                        {source.latest_observed_at ? ` · latest ${relativeTime(source.latest_observed_at)}` : ""}
                      </p>
                    </div>
                    {source.is_demo ? <Badge tone="outline" className="border-dashed">Demo</Badge> : null}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Staleness" description="Observations older than the platform threshold." />
          <CardContent>
            {staleness.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : staleness.isError ? (
              <ErrorState error={staleness.error} onRetry={() => void staleness.refetch()} compact title="Staleness unavailable" />
            ) : itemsOf(staleness.data).length === 0 ? (
              <EmptyState title="Nothing stale" description="No observations exceed the freshness threshold." />
            ) : (
              <TableWrap label="Stale observations">
                <THead><TR><TH>Crop</TH><TH>State</TH><TH>Age</TH><TH>Status</TH></TR></THead>
                <TBody>
                  {itemsOf(staleness.data).map((row, index) => (
                    <TR key={`${row.crop_id ?? index}-${row.state ?? ""}`}>
                      <TD>{row.crop_name ?? row.crop_id ?? "—"}</TD>
                      <TD>{row.state ?? "—"}</TD>
                      <TD>{row.age_hours !== null && row.age_hours !== undefined ? `${formatNumber(row.age_hours, 1)} h` : "—"}</TD>
                      <TD><Badge tone={row.stale ? "warning" : "success"}>{row.stale ? "Stale" : "Fresh"}</Badge></TD>
                    </TR>
                  ))}
                </TBody>
              </TableWrap>
            )}
          </CardContent>
        </Card>
      </div>

      <p className="mt-4 inline-flex items-start gap-2 rounded-xl border border-line bg-surface-elevated px-4 py-3 text-sm text-muted">
        <Info className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" />
        <span>
          A recommendation is only as good as its observation window. Demo observations are seeded examples and are marked as such.
          <TrendingUp className="ml-1 inline size-3.5" aria-hidden="true" /> Prices are per unit as stated, not per kilogram unless the unit says kg.
        </span>
      </p>
    </>
  );
}
