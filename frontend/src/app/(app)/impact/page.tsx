"use client";

import { useState } from "react";
import { BarChart3, Camera, Info } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { EstimateBadge } from "@/components/ui/badge";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Tabs } from "@/components/ui/tabs";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { BarSeriesChart } from "@/components/charts/bar-series-chart";
import { ChartFrame } from "@/components/charts/chart-frame";
import { useToast } from "@/components/ui/toast";
import { useImpact, useImpactRegional, useMetricDefinitions, useSnapshotImpact } from "@/lib/hooks/analytics";
import { useAuth } from "@/lib/auth/auth-context";
import { formatDate, formatNumber } from "@/lib/utils";
import type { ImpactMetric } from "@/lib/api/types";

function metricsOf(data: { metrics?: ImpactMetric[]; records?: ImpactMetric[] } | undefined): ImpactMetric[] {
  if (!data) return [];
  return data.metrics ?? data.records ?? [];
}

function MetricsTable({ metrics, caption }: { metrics: ImpactMetric[]; caption: string }) {
  return (
    <TableWrap label={caption}>
      <THead>
        <TR>
          <TH>Metric</TH>
          <TH>Value</TH>
          <TH>Calculation</TH>
          <TH>Source</TH>
          <TH>Period</TH>
          <TH>Type</TH>
        </TR>
      </THead>
      <TBody>
        {metrics.map((metric, index) => (
          <TR key={`${metric.key ?? metric.kind ?? metric.metric ?? index}`}>
            <TD>
              <p className="font-semibold text-ink">{metric.label ?? metric.kind ?? metric.metric ?? `Metric ${index + 1}`}</p>
              {metric.state ? <p className="text-xs text-muted">{metric.state}</p> : null}
            </TD>
            <TD>
              <p className="font-semibold">{formatNumber(metric.value, metric.value % 1 === 0 ? 0 : 2)}</p>
              <p className="text-xs text-muted">{metric.unit ?? "unit not stated"}</p>
            </TD>
            <TD className="max-w-64 text-xs text-muted">{metric.calculation ?? metric.computation ?? "Not stated by the API"}</TD>
            <TD className="max-w-48 text-xs text-muted">{metric.source ?? "Not stated"}</TD>
            <TD className="text-xs text-muted">
              {metric.period ?? ([formatDate(metric.period_start), formatDate(metric.period_end)].filter((v) => v !== "—").join(" – ") || "—")}
            </TD>
            <TD><EstimateBadge estimate={metric.is_estimate} /></TD>
          </TR>
        ))}
      </TBody>
    </TableWrap>
  );
}

export default function ImpactPage() {
  const [tab, setTab] = useState("national");
  const impact = useImpact();
  const regional = useImpactRegional({ group_by: "state" });
  const definitions = useMetricDefinitions();
  const snapshot = useSnapshotImpact();
  const { hasPermission } = useAuth();
  const { toast } = useToast();

  const metrics = metricsOf(impact.data);
  const regionalMetrics = metricsOf(regional.data);
  const chartData = metrics.slice(0, 6).map((metric) => ({
    label: metric.label ?? metric.kind ?? metric.metric ?? "Metric",
    value: metric.value,
  }));

  async function takeSnapshot() {
    try {
      await snapshot.mutateAsync({});
      toast({ title: "Impact snapshot recorded", description: "Staff-only snapshot written by the API.", tone: "success" });
    } catch (err) {
      toast({ title: "Could not record a snapshot", description: err instanceof Error ? err.message : "Unknown error", tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Impact"
        description="Every metric shows its value, unit, calculation, source and period, plus whether it is measured or estimated."
        actions={
          hasPermission("analytics:write") ? (
            <Button variant="outline" onClick={takeSnapshot} loading={snapshot.isPending}>
              <Camera className="size-4" aria-hidden="true" /> Record snapshot
            </Button>
          ) : (
            <Badge tone="outline">Read-only view</Badge>
          )
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card>
            <CardHeader title="Impact ledger" description="The API returns one row per metric record." />
            <CardContent>
              <Tabs
                label="Impact views"
                value={tab}
                onChange={setTab}
                items={[
                  {
                    id: "national",
                    label: "National",
                    content: impact.isLoading ? (
                      <SkeletonTable rows={5} cols={6} />
                    ) : impact.isError ? (
                      <ErrorState error={impact.error} onRetry={() => void impact.refetch()} />
                    ) : metrics.length === 0 ? (
                      <EmptyState title="No impact records" description="The impact endpoint returned no metrics. Nothing is inferred here." icon={<BarChart3 className="size-6" aria-hidden="true" />} />
                    ) : (
                      <MetricsTable metrics={metrics} caption="National impact metrics" />
                    ),
                  },
                  {
                    id: "regional",
                    label: "Regional",
                    content: regional.isLoading ? (
                      <SkeletonTable rows={5} cols={6} />
                    ) : regional.isError ? (
                      <ErrorState error={regional.error} onRetry={() => void regional.refetch()} title="Regional impact unavailable" />
                    ) : regionalMetrics.length === 0 ? (
                      <EmptyState title="No regional records" description="The regional impact endpoint returned no metrics." />
                    ) : (
                      <MetricsTable metrics={regionalMetrics} caption="Regional impact metrics" />
                    ),
                  },
                  {
                    id: "definitions",
                    label: "Definitions",
                    content: definitions.isLoading ? (
                      <SkeletonTable rows={4} cols={4} />
                    ) : definitions.isError ? (
                      <ErrorState error={definitions.error} onRetry={() => void definitions.refetch()} title="Definitions unavailable" />
                    ) : (definitions.data?.definitions ?? definitions.data?.metrics ?? []).length === 0 ? (
                      <EmptyState title="No definitions" description="The definitions endpoint returned no metric definitions." />
                    ) : (
                      <ul className="space-y-2">
                        {(definitions.data?.definitions ?? []).map((definition) => (
                          <li key={definition.key} className="rounded-lg border border-line px-3 py-2">
                            <p className="text-sm font-semibold text-ink">{definition.label ?? definition.key}</p>
                            <p className="text-xs text-muted">Calculation: {definition.calculation ?? "not stated"}</p>
                            <p className="text-xs text-muted">Unit: {definition.unit ?? "—"} · Source: {definition.source ?? "—"}</p>
                          </li>
                        ))}
                        {(definitions.data?.metrics ?? []).map((definition, index) => (
                          <li key={`${definition.key ?? index}`} className="rounded-lg border border-line px-3 py-2">
                            <p className="text-sm font-semibold text-ink">{definition.label ?? definition.kind ?? definition.metric ?? definition.key ?? "Metric"}</p>
                            <p className="text-xs text-muted">Calculation: {definition.calculation ?? definition.computation ?? "not stated"}</p>
                            <p className="text-xs text-muted">Unit: {definition.unit ?? "—"} · Source: {definition.source ?? "—"}</p>
                          </li>
                        ))}
                      </ul>
                    ),
                  },
                ]}
              />
              {impact.data?.as_of ? <p className="mt-3 text-xs text-muted">As of {impact.data.as_of}{impact.data.period ? ` · period ${impact.data.period}` : ""}</p> : null}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          <ChartFrame title="Metric comparison" description="First six metric values as returned." empty={chartData.length === 0}>
            <BarSeriesChart data={chartData} valueLabel="Value" height={260} />
          </ChartFrame>

          <Card>
            <CardHeader title="Reading this page" />
            <CardContent>
              <ul className="space-y-2 text-sm text-muted">
                <li className="flex gap-2"><Info className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" /> Measured metrics come from recorded platform events.</li>
                <li className="flex gap-2"><Info className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" /> Estimates are labelled and are not counted as verified rescues.</li>
                <li className="flex gap-2"><Info className="mt-0.5 size-4 shrink-0 text-primary" aria-hidden="true" /> Currency values are NGN unless the unit says otherwise.</li>
              </ul>
            </CardContent>
          </Card>
        </div>
      </div>
    </>
  );
}
