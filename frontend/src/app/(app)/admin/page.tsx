"use client";

import Link from "next/link";
import { Activity, ArrowRight, BadgeCheck, Bot, Eye, ShieldAlert } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { SkeletonCards, SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useAdminHealth, useAdminListings, useVerificationQueue } from "@/lib/hooks/admin";
import { useCommandCentre } from "@/lib/hooks/ai";
import { useRiskDashboard } from "@/lib/hooks/risk";
import { useFoodLossDashboard } from "@/lib/hooks/food-loss";
import { useDisputes } from "@/lib/hooks/disputes";
import { ModuleNotAvailable } from "@/components/domain/module-panel";
import { itemsOf } from "@/lib/api/collection";
import { formatNaira, formatNumber, relativeTime } from "@/lib/utils";

function AdminDashboard() {
  const health = useAdminHealth();
  const verifications = useVerificationQueue();
  const moderation = useAdminListings({ status: "pending_review", per_page: 5 });
  const command = useCommandCentre();
  const risk = useRiskDashboard();
  const foodLoss = useFoodLossDashboard();
  const disputes = useDisputes({ status: "open", per_page: 5 });

  const queue = verifications.data;
  const verificationCount = (queue?.farmers?.length ?? 0) + (queue?.buyers?.length ?? 0) + (queue?.transporters?.length ?? 0) + (queue?.items?.length ?? 0);
  const moderationRows = itemsOf(moderation.data);
  const disputeRows = itemsOf(disputes.data);
  const agents = command.data?.agents ?? [];
  const failingAgents = agents.filter((a) => (a.last_run_status ?? a.status) === "failed" || (a.failures ?? 0) > 0);
  const healthStatus = health.data?.status ?? (health.isError ? "unreachable" : "checking");

  return (
    <>
      <PageHeader
        title="Admin dashboard"
        description="Verification, moderation, disputes and the health of the AI orchestration layer."
        actions={
          <>
            <Link href="/admin/verifications" className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 font-semibold text-primary-ink hover:bg-primary-hover">
              <BadgeCheck className="size-4" aria-hidden="true" /> Verification queue
            </Link>
            <Link href="/ai/command-centre" className="inline-flex min-h-11 items-center gap-2 rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary">
              <Activity className="size-4" aria-hidden="true" /> Agent activity
            </Link>
          </>
        }
      />

      {health.isError ? (
        <ErrorState error={health.error} onRetry={() => void health.refetch()} title="System health endpoint unavailable" compact className="mb-4" />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Pending verifications"
          value={verifications.isLoading ? "—" : formatNumber(verificationCount)}
          hint="Farmers, buyers and transporters"
          icon={<BadgeCheck className="size-5" />}
          loading={verifications.isLoading}
          tone={verificationCount > 0 ? "warning" : "default"}
        />
        <StatCard label="Moderation queue" value={moderation.isLoading ? "—" : moderationRows.length} hint="Listings awaiting review" icon={<Eye className="size-5" />} loading={moderation.isLoading} />
        <StatCard label="Open disputes" value={disputes.isLoading ? "—" : disputeRows.length} hint="Order disputes needing attention" icon={<ShieldAlert className="size-5" />} loading={disputes.isLoading} tone={disputeRows.length > 0 ? "danger" : "default"} />
        <StatCard
          label="System health"
          value={<span className="text-2xl capitalize">{String(healthStatus).replace(/_/g, " ")}</span>}
          hint={health.data?.database ? `Database: ${health.data.database}` : "From /admin/health"}
          icon={<Activity className="size-5" />}
          loading={health.isLoading}
          tone={health.isError ? "danger" : "primary"}
        />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Moderation queue" description="Newest listings awaiting approval." actions={<Link href="/admin/moderation" className="text-sm font-semibold text-primary underline">Open queue</Link>} />
          <CardContent>
            {moderation.isLoading ? (
              <SkeletonTable rows={4} cols={3} />
            ) : moderation.isError ? (
              <ErrorState error={moderation.error} onRetry={() => void moderation.refetch()} compact />
            ) : moderationRows.length === 0 ? (
              <EmptyState title="Queue is clear" description="No listings are waiting for moderation." icon={<Eye className="size-6" aria-hidden="true" />} />
            ) : (
              <ul className="divide-y divide-line">
                {moderationRows.map((listing) => (
                  <li key={listing.id} className="flex flex-wrap items-center justify-between gap-2 py-2 first:pt-0 last:pb-0">
                    <div className="min-w-0">
                      <Link href={`/marketplace/${listing.id}`} className="truncate text-sm font-semibold text-primary hover:underline">
                        {listing.crop_name} · {listing.reference}
                      </Link>
                      <p className="text-xs text-muted">{listing.state ?? "—"} · listed {relativeTime(listing.created_at)}</p>
                    </div>
                    <StatusBadge status={listing.status} />
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Agent health" description="Last run status per agent." actions={<Link href="/ai/command-centre" className="text-sm font-semibold text-primary underline">Details</Link>} />
          <CardContent>
            {command.isLoading ? (
              <SkeletonCards count={2} />
            ) : command.isError ? (
              <ModuleNotAvailable
                title="Agent command centre"
                endpoint="GET /ai/command-centre"
                description="The AI orchestration router does not expose the command-centre payload yet, so no agent metrics are shown here."
                expected={["Running and queued AI tasks with durations and token spend", "Per-agent last-run status and recent tool calls"]}
                compact
              />
            ) : agents.length === 0 ? (
              <EmptyState title="No agent registry yet" description="The command centre returned no agents." icon={<Bot className="size-6" aria-hidden="true" />} />
            ) : (
              <ul className="space-y-2">
                {agents.slice(0, 6).map((agent, index) => (
                  <li key={agent.name ?? agent.agent_name ?? index} className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium text-ink">{(agent.name ?? agent.agent_name ?? "Agent").replace(/_/g, " ")}</span>
                    <StatusBadge status={agent.last_run_status ?? agent.status} />
                  </li>
                ))}
              </ul>
            )}
            {failingAgents.length > 0 ? (
              <p className="mt-3 text-xs font-semibold text-danger">{failingAgents.length} agent{failingAgents.length === 1 ? "" : "s"} reporting failures</p>
            ) : null}
            {command.data?.totals ? (
              <p className="mt-3 text-xs text-muted">
                {formatNumber(command.data.totals.tokens ?? 0)} tokens · ${(command.data.totals.cost_usd ?? 0).toFixed(2)} spend
              </p>
            ) : null}
          </CardContent>
        </Card>
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader
            title="Food loss pulse"
            description="Measured from active listings and verified deliveries."
            actions={<Link href="/food-loss" className="text-sm font-semibold text-primary underline">Open workspace</Link>}
          />
          <CardContent>
            {foodLoss.isLoading ? (
              <SkeletonCards count={2} />
            ) : foodLoss.isError ? (
              <ErrorState error={foodLoss.error} onRetry={() => void foodLoss.refetch()} compact title="Food loss dashboard unavailable" />
            ) : (
              <dl className="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">At risk</dt>
                  <dd className="font-semibold text-ink">{formatNumber(foodLoss.data?.kg_at_risk ?? 0, 0)} kg</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Value at risk</dt>
                  <dd className="font-semibold text-ink">{formatNaira(foodLoss.data?.value_at_risk_ngn ?? 0, { compact: true })}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Rescued (verified)</dt>
                  <dd className="font-semibold text-ink">{formatNumber(foodLoss.data?.rescued_kg_verified ?? 0, 0)} kg</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Listings assessed</dt>
                  <dd className="font-semibold text-ink">{formatNumber(foodLoss.data?.listings_assessed ?? 0)}</dd>
                </div>
                {foodLoss.data?.by_urgency ? (
                  <div className="col-span-2 mt-1 flex flex-wrap gap-1.5">
                    {Object.entries(foodLoss.data.by_urgency).map(([level, count]) => (
                      <Badge key={level} tone={level === "critical" ? "danger" : level === "high" ? "warning" : "neutral"}>
                        {level}: {formatNumber(count)}
                      </Badge>
                    ))}
                  </div>
                ) : null}
              </dl>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader
            title="Operational risk"
            description="Open alerts by severity from the risk agent."
            actions={<Link href="/risk" className="text-sm font-semibold text-primary underline">All alerts</Link>}
          />
          <CardContent>
            {risk.isLoading ? (
              <SkeletonCards count={2} />
            ) : risk.isError ? (
              <ErrorState error={risk.error} onRetry={() => void risk.refetch()} compact title="Risk dashboard unavailable" />
            ) : (
              <dl className="grid grid-cols-2 gap-3 text-sm">
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Open alerts</dt>
                  <dd className="font-semibold text-ink">{formatNumber(risk.data?.open_alerts ?? 0)}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Critical / high</dt>
                  <dd className="font-semibold text-ink">
                    {formatNumber(risk.data?.critical_open ?? 0)} / {formatNumber(risk.data?.high_open ?? 0)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Reviewed today</dt>
                  <dd className="font-semibold text-ink">{formatNumber(risk.data?.reviewed_today ?? 0)}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Escalated</dt>
                  <dd className="font-semibold text-ink">{formatNumber(risk.data?.escalated ?? 0)}</dd>
                </div>
                {risk.data?.by_risk_type && Object.keys(risk.data.by_risk_type).length > 0 ? (
                  <div className="col-span-2 mt-1 flex flex-wrap gap-1.5">
                    {Object.entries(risk.data.by_risk_type).map(([type, count]) => (
                      <Badge key={type} tone="outline">
                        {type.replace(/_/g, " ")}: {formatNumber(count)}
                      </Badge>
                    ))}
                  </div>
                ) : null}
              </dl>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader title="Administration shortcuts" description="Every queue, with its own filters and actions." />
        <CardContent>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {[
              { href: "/admin/users", label: "Users", detail: "Roles, suspensions, verification" },
              { href: "/admin/verifications", label: "Verifications", detail: "Approve or reject profiles" },
              { href: "/admin/moderation", label: "Moderation", detail: "Listing approvals" },
              { href: "/admin/transactions", label: "Transactions", detail: "Payments and refunds" },
              { href: "/admin/disputes", label: "Disputes", detail: "Review and resolve" },
              { href: "/admin/config", label: "Configuration", detail: "Platform settings" },
              { href: "/admin/audit-log", label: "Audit log", detail: "Every recorded action" },
              { href: "/admin/support-tickets", label: "Support", detail: "Ticket triage" },
            ].map((item) => (
              <Link key={item.href} href={item.href} className="flex min-h-20 items-center justify-between gap-2 rounded-lg border border-line px-3 py-2 hover:border-primary hover:bg-forest-50/40">
                <span>
                  <span className="block text-sm font-semibold text-ink">{item.label}</span>
                  <span className="block text-xs text-muted">{item.detail}</span>
                </span>
                <ArrowRight className="size-4 shrink-0 text-primary" aria-hidden="true" />
              </Link>
            ))}
          </div>
          {health.data?.provider_modes ? (
            <div className="mt-4 flex flex-wrap gap-1.5">
              {Object.entries(health.data.provider_modes).map(([key, value]) => (
                <Badge key={key} tone="outline">
                  {key}: {String(value)}
                </Badge>
              ))}
            </div>
          ) : null}
        </CardContent>
      </Card>
    </>
  );
}

export default function AdminDashboardPage() {
  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <AdminDashboard />
    </AuthGuard>
  );
}
