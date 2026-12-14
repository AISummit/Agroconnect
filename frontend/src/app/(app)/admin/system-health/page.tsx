"use client";

import { Activity, Database, HeartPulse, Server } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useAdminHealth, useAdminUsage } from "@/lib/hooks/admin";
import { useAiHealth } from "@/lib/hooks/ai";
import { formatDateTime, formatNumber, titleCase } from "@/lib/utils";

export default function SystemHealthPage() {
  const health = useAdminHealth();
  const aiHealth = useAiHealth();
  const usage = useAdminUsage();
  const data = health.data;
  const counts = data?.counts ?? {};
  const runtimeMode = data?.runtime_mode ?? aiHealth.data?.runtime_mode ?? {};

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader title="System health" description="Database probe, provider runtime modes and job runs. Refreshes every 15 seconds." />

      {health.isError ? <ErrorState error={health.error} onRetry={() => void health.refetch()} className="mb-4" title="Health endpoint unavailable" /> : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Status" value={health.isLoading ? "—" : titleCase(String(data?.status ?? (health.isError ? "unreachable" : "unknown")))} hint={data?.version ? `Version ${data.version}` : "From /admin/health"} icon={<HeartPulse className="size-5" />} loading={health.isLoading} tone={health.isError ? "danger" : "primary"} />
        <StatCard label="Database" value={health.isLoading ? "—" : titleCase(String(data?.database ?? "unknown"))} hint="Probe reported by the API" icon={<Database className="size-5" />} loading={health.isLoading} />
        <StatCard label="Uptime" value={health.isLoading ? "—" : data?.uptime_seconds ? `${formatNumber(Math.floor(data.uptime_seconds / 60))} min` : "—"} hint="Process uptime" icon={<Server className="size-5" />} loading={health.isLoading} />
        <StatCard label="Tracked records" value={health.isLoading ? "—" : formatNumber(Object.values(counts).reduce((sum, value) => sum + (typeof value === "number" ? value : 0), 0))} hint="Sum of reported table counts" icon={<Activity className="size-5" />} loading={health.isLoading} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Runtime modes" description="Which providers are live and which are labelled fallbacks." />
          <CardContent>
            {health.isLoading && aiHealth.isLoading ? (
              <Skeleton className="h-32 w-full" />
            ) : Object.keys(runtimeMode).length === 0 ? (
              <EmptyState title="No runtime modes" description="Neither health endpoint returned provider modes." />
            ) : (
              <dl className="space-y-1">
                {Object.entries(runtimeMode).map(([key, value]) => (
                  <div key={key} className="flex items-center justify-between gap-2 border-b border-line py-1.5 last:border-0">
                    <dt className="text-sm text-muted">{titleCase(key)}</dt>
                    <dd><Badge tone={value === "live" || value === "sandbox_demo" ? "success" : value === "dry_run" || value === "heuristic" ? "warning" : "outline"}>{String(value)}</Badge></dd>
                  </div>
                ))}
              </dl>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="AI health" description="Orchestrator and provider mode." />
          <CardContent>
            {aiHealth.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : aiHealth.isError ? (
              <ErrorState error={aiHealth.error} onRetry={() => void aiHealth.refetch()} compact />
            ) : aiHealth.data ? (
              <dl className="space-y-1">
                {Object.entries(aiHealth.data)
                  .filter(([, value]) => ["string", "number", "boolean"].includes(typeof value))
                  .map(([key, value]) => (
                    <div key={key} className="flex items-center justify-between gap-2 border-b border-line py-1.5 last:border-0">
                      <dt className="text-sm text-muted">{titleCase(key)}</dt>
                      <dd className="text-sm font-medium text-ink">{String(value)}</dd>
                    </div>
                  ))}
              </dl>
            ) : (
              <EmptyState title="No AI health payload" description="The AI health endpoint returned an empty body." />
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader title="Job runs" description="Background jobs recorded by the platform." />
        <CardContent>
          {health.isLoading ? (
            <Skeleton className="h-32 w-full" />
          ) : (data?.jobs ?? []).length === 0 ? (
            <EmptyState title="No job runs reported" description="The health payload did not include job history." />
          ) : (
            <TableWrap label="Job runs">
              <THead><TR><TH>Task</TH><TH>Status</TH><TH>Last run</TH><TH>Error</TH></TR></THead>
              <TBody>
                {(data?.jobs ?? []).map((job, index) => (
                  <TR key={`${job.task_name ?? index}`}>
                    <TD>{job.task_name ?? "—"}</TD>
                    <TD><Badge tone={job.status === "failed" ? "danger" : job.status === "success" ? "success" : "neutral"}>{titleCase(job.status ?? "unknown")}</Badge></TD>
                    <TD className="text-xs text-muted">{formatDateTime(job.last_run_at)}</TD>
                    <TD className="text-xs text-danger">{job.error ?? "—"}</TD>
                  </TR>
                ))}
              </TBody>
            </TableWrap>
          )}
        </CardContent>
      </Card>

      <Card className="mt-4">
        <CardHeader title="Usage" description="Counts the API exposes for platform usage." />
        <CardContent>
          {usage.isLoading ? (
            <Skeleton className="h-24 w-full" />
          ) : usage.isError ? (
            <ErrorState error={usage.error} onRetry={() => void usage.refetch()} compact title="Usage unavailable" />
          ) : usage.data ? (
            <dl className="grid gap-2 sm:grid-cols-3">
              {Object.entries(usage.data).map(([key, value]) => (
                <div key={key} className="rounded-lg border border-line px-3 py-2">
                  <dt className="text-xs uppercase tracking-wide text-muted">{titleCase(key)}</dt>
                  <dd className="text-sm font-semibold text-ink">{typeof value === "number" ? formatNumber(value) : typeof value === "string" ? value : JSON.stringify(value)}</dd>
                </div>
              ))}
            </dl>
          ) : (
            <EmptyState title="No usage payload" description="The usage endpoint returned an empty body." />
          )}
        </CardContent>
      </Card>
    </AuthGuard>
  );
}
