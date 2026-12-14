"use client";

import Link from "next/link";
import { ArrowRight, BadgeCheck, Package, TrendingUp, Users } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { ModuleNotAvailable } from "@/components/domain/module-panel";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { SkeletonCards, SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useCooperativeDashboard } from "@/lib/hooks/analytics";
import { useCooperatives } from "@/lib/hooks/users";
import { useListings } from "@/lib/hooks/listings";
import { useDemandSummary } from "@/lib/hooks/demand";
import { itemsOf } from "@/lib/api/collection";
import { formatDate, formatNaira, formatNumber, formatQuantity } from "@/lib/utils";

function CooperativeDashboardView() {
  const overview = useCooperativeDashboard();
  const cooperatives = useCooperatives();
  const supply = useListings({ state: "Kwara", status: "active", per_page: 12, sort: "quantity_kg" });
  const demand = useDemandSummary({ state: "Kwara" });

  const overviewData = overview.data;
  const coopRows = itemsOf(cooperatives.data);
  const supplyRows = itemsOf(supply.data);
  const totalKg = supplyRows.reduce((sum, l) => sum + (l.quantity_kg ?? 0), 0);
  const demandRows = demand.data?.rows ?? [];
  const demandTotals = demand.data?.totals;

  return (
    <>
      <PageHeader
        title={typeof overviewData?.cooperative?.name === "string" ? overviewData.cooperative.name : "Cooperative dashboard"}
        description="Aggregated member supply and open demand in Kwara State, computed from cooperative records and live listings."
        actions={
          <Link
            href="/marketplace"
            className="inline-flex min-h-11 items-center gap-2 rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary"
          >
            View marketplace
          </Link>
        }
      />

      {overview.isError ? (
        <ErrorState
          error={overview.error}
          onRetry={() => void overview.refetch()}
          title="Cooperative overview unavailable"
          compact
          className="mb-4"
        />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Cooperative members"
          value={overview.isLoading ? "—" : formatNumber(Number(overviewData?.cooperative?.member_count ?? 0))}
          hint={
            overviewData?.cooperative?.verified
              ? "Verified cooperative record"
              : `${formatNumber(overviewData?.farmers ?? 0)} farmer profiles linked`
          }
          icon={<Users className="size-5" />}
          loading={overview.isLoading}
          tone="primary"
        />
        <StatCard
          label="Active listings"
          value={overview.isLoading ? "—" : formatNumber(overviewData?.listings?.active ?? 0)}
          hint={`${formatNumber(overviewData?.listings?.total ?? 0)} listings under this scope`}
          icon={<Package className="size-5" />}
          loading={overview.isLoading}
        />
        <StatCard
          label="Completed orders"
          value={overview.isLoading ? "—" : formatNumber(overviewData?.completed_orders ?? 0)}
          hint={`${formatNumber(overviewData?.completed_volume_kg ?? 0, 0)} kg delivered`}
          icon={<BadgeCheck className="size-5" />}
          loading={overview.isLoading}
        />
        <StatCard
          label="Completed value"
          value={overview.isLoading ? "—" : formatNaira(overviewData?.completed_value_ngn ?? 0, { compact: true })}
          hint="Only delivered and completed orders count"
          icon={<TrendingUp className="size-5" />}
          loading={overview.isLoading}
        />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Cooperatives" description="Verification and contact records from /farmers/cooperatives." />
          <CardContent>
            {cooperatives.isLoading ? (
              <SkeletonCards count={2} />
            ) : cooperatives.isError ? (
              <ErrorState error={cooperatives.error} onRetry={() => void cooperatives.refetch()} compact title="Cooperative list unavailable" />
            ) : coopRows.length === 0 ? (
              <EmptyState title="No cooperative records" description="No cooperative has been registered through the farmers module yet." />
            ) : (
              <ul className="space-y-2">
                {coopRows.map((coop) => (
                  <li key={coop.id} className="rounded-lg border border-line px-3 py-2">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-ink">{coop.name}</p>
                        <p className="text-xs text-muted">
                          {coop.code ? `${coop.code} · ` : ""}
                          {coop.state ?? "—"}
                          {coop.lga ? ` · ${coop.lga}` : ""}
                          {coop.member_count !== undefined ? ` · ${formatNumber(coop.member_count)} members` : ""}
                        </p>
                      </div>
                      <Badge tone={coop.is_verified ? "success" : "warning"}>{coop.is_verified ? "Verified" : "Unverified"}</Badge>
                    </div>
                    {coop.contact_name || coop.contact_phone ? (
                      <p className="mt-1 text-xs text-muted">
                        Contact: {coop.contact_name ?? "—"}
                        {coop.contact_phone ? ` · ${coop.contact_phone}` : ""}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader
            title="Open demand by crop"
            description="Aggregated from open buyer requests in this state."
            actions={
              demandTotals ? (
                <Badge tone="outline">
                  {formatNumber(demandTotals.demand_count ?? 0)} requests · {formatNumber(demandTotals.remaining_kg ?? 0, 0)} kg open
                </Badge>
              ) : null
            }
          />
          <CardContent>
            {demand.isLoading ? (
              <SkeletonTable rows={3} cols={2} />
            ) : demand.isError ? (
              <ErrorState error={demand.error} onRetry={() => void demand.refetch()} compact title="Demand summary unavailable" />
            ) : demandRows.length === 0 ? (
              <EmptyState title="No open demand" description="Nothing is currently requested in this state." />
            ) : (
              <ul className="space-y-2">
                {demandRows.map((row, index) => (
                  <li
                    key={row.crop_id ?? `${row.crop_name}-${index}`}
                    className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2"
                  >
                    <div className="min-w-0">
                      <p className="text-sm font-semibold text-ink">{row.crop_name ?? "Crop"}</p>
                      <p className="text-xs text-muted">
                        {formatNumber(row.demand_count ?? 0)} request{(row.demand_count ?? 0) === 1 ? "" : "s"}
                        {row.buyers !== undefined ? ` · ${formatNumber(row.buyers)} buyer${row.buyers === 1 ? "" : "s"}` : ""}
                        {row.earliest_required_by ? ` · needed by ${formatDate(row.earliest_required_by)}` : ""}
                      </p>
                    </div>
                    <div className="text-right">
                      <p className="text-sm font-semibold text-ink">{formatQuantity(row.remaining_kg, "kg")}</p>
                      <p className="text-xs text-muted">of {formatQuantity(row.quantity_kg, "kg")} requested</p>
                    </div>
                  </li>
                ))}
              </ul>
            )}
            <Link href="/demand" className="mt-3 inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline">
              Demand board <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          </CardContent>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader
          title="Aggregated supply"
          description="Active Kwara listings, largest volume first."
          actions={
            <Link href="/marketplace" className="inline-flex items-center gap-1 text-sm font-semibold text-primary underline">
              Marketplace <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          }
        />
        <CardContent>
          {supply.isLoading ? (
            <SkeletonTable rows={5} cols={4} />
          ) : supply.isError ? (
            <ErrorState error={supply.error} onRetry={() => void supply.refetch()} compact />
          ) : supplyRows.length === 0 ? (
            <EmptyState title="No active supply" description="Farmers have not published active listings in Kwara yet." />
          ) : (
            <>
              <p className="mb-3 text-sm text-muted">
                {formatNumber(supplyRows.length)} listings on this page · {formatNumber(totalKg, 0)} kg available in total
              </p>
              <TableWrap label="Aggregated supply">
                <THead>
                  <TR>
                    <TH>Crop</TH>
                    <TH>Volume</TH>
                    <TH>Price</TH>
                    <TH>Location</TH>
                    <TH>Status</TH>
                  </TR>
                </THead>
                <TBody>
                  {supplyRows.map((listing) => (
                    <TR key={listing.id}>
                      <TD>
                        <Link href={`/marketplace/${listing.id}`} className="font-semibold text-primary hover:underline">
                          {listing.crop_name}
                        </Link>
                        <p className="text-xs text-muted">{listing.reference}</p>
                      </TD>
                      <TD>{formatQuantity(listing.quantity_kg ?? listing.quantity, listing.unit)}</TD>
                      <TD>{formatNaira(listing.unit_price)}</TD>
                      <TD>
                        {listing.state ?? "—"}
                        {listing.lga ? ` · ${listing.lga}` : ""}
                      </TD>
                      <TD>
                        <StatusBadge status={listing.status} />
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </TableWrap>
            </>
          )}
        </CardContent>
      </Card>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <ModuleNotAvailable
          title="Member roster"
          endpoint="GET /farmers?cooperative_id={id}"
          description="Per-member supply and reliability are aggregated today; a filtered member roster endpoint is not part of the current contract."
          expected={["Member names, verification status and reliability scores", "Per-member volume and completed-order history"]}
        />
        <ModuleNotAvailable
          title="Cooperative settlement ledger"
          endpoint="GET /payments?cooperative_id={id}"
          description="Payments are recorded per order. A cooperative-level settlement summary endpoint is not implemented yet."
          expected={["Collected vs pending amounts", "Payout schedule per member"]}
        />
      </div>
    </>
  );
}

export default function CooperativeDashboardPage() {
  return (
    <AuthGuard roles={["cooperative_manager", "admin", "support_officer"]}>
      <CooperativeDashboardView />
    </AuthGuard>
  );
}
