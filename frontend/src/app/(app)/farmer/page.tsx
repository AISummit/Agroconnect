"use client";

import Link from "next/link";
import { AlertTriangle, ArrowRight, ClipboardList, Leaf, PackagePlus, TrendingUp, Wallet } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { StatusBadge, Badge } from "@/components/ui/badge";
import { SkeletonCards, SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Progress } from "@/components/ui/progress";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useMyListings } from "@/lib/hooks/listings";
import { useOrderStats } from "@/lib/hooks/orders";
import { useFoodLossRisks } from "@/lib/hooks/food-loss";
import { useFarmerAnalytics, useFarmerProfile } from "@/lib/hooks/users";
import { useAuth } from "@/lib/auth/auth-context";
import { itemsOf } from "@/lib/api/collection";
import type { FoodLossRisk } from "@/lib/api/types";
import { formatNaira, formatNumber, formatPercent, formatQuantity, titleCase } from "@/lib/utils";

/** The risk endpoint nests urgency/perishability; flatten just what the card shows. */
function riskSummary(risk: FoodLossRisk) {
  const urgency = typeof risk.urgency === "object" && risk.urgency !== null ? risk.urgency : null;
  const perishability = typeof risk.perishability === "object" && risk.perishability !== null ? risk.perishability : null;
  const hours = urgency?.remaining_usable_hours ?? perishability?.remaining_usable_hours ?? risk.remaining_usable_hours ?? null;
  const level = (urgency?.class ?? (typeof risk.urgency === "string" ? risk.urgency : risk.urgency_class) ?? "at risk").toLowerCase();
  return {
    hours,
    level,
    score: urgency?.score ?? risk.risk_score ?? null,
    quantityKg: risk.available_kg ?? risk.quantity_kg ?? risk.quantity ?? null,
    value: risk.value_at_risk_ngn ?? risk.value_at_risk ?? null,
  };
}

function FarmerDashboard() {
  const { user } = useAuth();
  const listings = useMyListings({ per_page: 6, sort: "created_at", order: "desc" });
  const orders = useOrderStats();
  const risks = useFoodLossRisks({ per_page: 5 });
  const profile = useFarmerProfile();
  const analytics = useFarmerAnalytics();

  const rows = itemsOf(listings.data);
  const riskRows = itemsOf(risks.data);
  const stats = orders.data;
  const summary = analytics.data;
  const verification = profile.data?.verification_status ?? user?.verification_status;
  const firstName = user?.full_name?.split(" ")[0];

  return (
    <>
      <PageHeader
        title={firstName ? `Good day, ${firstName}` : "Farmer dashboard"}
        description="Your supply at a glance: what is listed, what is selling, and what needs to move before it spoils."
        actions={
          <>
            <Link
              href="/listings/new"
              className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 font-semibold text-primary-ink hover:bg-primary-hover"
            >
              <PackagePlus className="size-4" aria-hidden="true" />
              New listing
            </Link>
            <Link
              href="/marketplace"
              className="inline-flex min-h-11 items-center gap-2 rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary"
            >
              Marketplace
            </Link>
          </>
        }
      />

      {verification && verification !== "verified" ? (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-2 rounded-xl border border-amber-200 bg-warning-soft px-4 py-3 text-sm">
          <p className="text-warning">
            <strong>Verification {titleCase(verification).toLowerCase()}.</strong> Verified farmers appear higher in buyer
            searches.
          </p>
          <Link href="/settings" className="font-semibold text-warning underline">
            Complete your profile
          </Link>
        </div>
      ) : null}

      {analytics.isError ? (
        <ErrorState error={analytics.error} onRetry={() => void analytics.refetch()} title="Farmer analytics unavailable" compact className="mb-4" />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          label="Active listings"
          value={analytics.isLoading ? "—" : formatNumber(summary?.listings_active ?? 0)}
          hint={`${formatNumber(summary?.listings_total ?? 0)} listings in total`}
          icon={<ClipboardList className="size-5" />}
          loading={analytics.isLoading}
          tone="primary"
        />
        <StatCard
          label="Produce available"
          value={analytics.isLoading ? "—" : formatNumber(summary?.volume_available_kg ?? 0, 0)}
          unit="kg"
          hint={`${formatNumber(summary?.volume_listed_kg ?? 0, 0)} kg listed overall`}
          icon={<Leaf className="size-5" />}
          loading={analytics.isLoading}
        />
        <StatCard
          label="Revenue recorded"
          value={analytics.isLoading ? "—" : formatNaira(summary?.revenue_ngn ?? 0, { compact: true })}
          hint={
            orders.isLoading
              ? "Loading order totals…"
              : stats
                ? `${formatNumber(summary?.completed_orders ?? 0)} completed · ${formatNaira(stats.gross_value, { compact: true })} order value`
                : "From /farmers/me/analytics"
          }
          icon={<Wallet className="size-5" />}
          loading={analytics.isLoading}
        />
        <StatCard
          label="Reliability score"
          value={analytics.isLoading ? "—" : formatPercent(summary?.reliability_score ?? profile.data?.reliability_score)}
          hint={summary?.matches_total !== undefined ? `${formatNumber(summary.matches_total)} matches so far` : "From your farmer profile"}
          icon={<TrendingUp className="size-5" />}
          loading={analytics.isLoading}
        />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader
            title="My listings"
            description="Most recent first. Drafts, pending review and live produce."
            actions={
              <Link href="/listings/new" className="text-sm font-semibold text-primary underline">
                Add another
              </Link>
            }
          />
          <CardContent>
            {listings.isLoading ? (
              <SkeletonTable rows={4} cols={4} />
            ) : listings.isError ? (
              <ErrorState error={listings.error} onRetry={() => void listings.refetch()} compact />
            ) : rows.length === 0 ? (
              <EmptyState
                title="No listings yet"
                description="List your first harvest with the four-step wizard. You can save a draft and finish later."
                action={
                  <Link href="/listings/new" className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 font-semibold text-primary-ink">
                    Create a listing
                  </Link>
                }
              />
            ) : (
              <TableWrap label="My listings">
                <THead>
                  <TR>
                    <TH>Crop</TH>
                    <TH>Quantity</TH>
                    <TH>Price</TH>
                    <TH>Status</TH>
                    <TH>
                      <span className="sr-only">Open</span>
                    </TH>
                  </TR>
                </THead>
                <TBody>
                  {rows.map((listing) => (
                    <TR key={listing.id}>
                      <TD>
                        <p className="font-semibold text-ink">{listing.crop_name}</p>
                        <p className="text-xs text-muted">
                          {listing.reference}
                          {listing.quality_grade ? ` · grade ${listing.quality_grade}` : ""}
                        </p>
                      </TD>
                      <TD>{formatQuantity(listing.quantity, listing.unit)}</TD>
                      <TD>
                        {formatNaira(listing.unit_price)}
                        {listing.unit ? <span className="text-xs text-muted"> / {listing.unit.replace(/_/g, " ")}</span> : null}
                      </TD>
                      <TD>
                        <StatusBadge status={listing.status} />
                      </TD>
                      <TD>
                        <Link href={`/marketplace/${listing.id}`} className="inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline">
                          View <ArrowRight className="size-3.5" aria-hidden="true" />
                        </Link>
                      </TD>
                    </TR>
                  ))}
                </TBody>
              </TableWrap>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Harvest urgency" description="Highest spoilage risk first." />
          <CardContent>
            {risks.isLoading ? (
              <div className="space-y-3">
                <SkeletonCards count={2} />
              </div>
            ) : risks.isError ? (
              <ErrorState error={risks.error} onRetry={() => void risks.refetch()} compact title="Urgency ranking unavailable" />
            ) : riskRows.length === 0 ? (
              <EmptyState
                title="Nothing at risk"
                description="No perishability risk returned for your listings right now."
                icon={<Leaf className="size-6" aria-hidden="true" />}
              />
            ) : (
              <ul className="space-y-3">
                {riskRows.map((risk) => {
                  const view = riskSummary(risk);
                  return (
                    <li key={risk.listing_id} className="rounded-lg border border-line p-3">
                      <div className="flex items-start justify-between gap-2">
                        <div className="min-w-0">
                          <p className="text-sm font-semibold text-ink">{risk.crop_name ?? "Produce"}</p>
                          <p className="text-xs text-muted">
                            {formatQuantity(view.quantityKg, risk.unit)}
                            {view.hours !== null ? ` · ${formatNumber(view.hours, 0)} h usable` : ""}
                          </p>
                        </div>
                        <Badge tone={view.level === "critical" ? "danger" : view.level === "high" ? "warning" : "info"}>
                          {titleCase(view.level)}
                        </Badge>
                      </div>
                      {view.value ? (
                        <p className="mt-1 text-xs text-muted">{formatNaira(view.value, { compact: true })} at risk</p>
                      ) : null}
                      <Progress
                        className="mt-2"
                        size="sm"
                        value={view.score ?? 0}
                        label="Urgency score"
                        showValue
                        valueText={view.score !== null ? `${formatNumber(view.score, 0)} / 100` : "Not scored"}
                        tone={view.level === "critical" ? "danger" : view.level === "high" ? "warning" : "primary"}
                      />
                      <Link href={`/food-loss?listing=${risk.listing_id}`} className="mt-2 inline-flex items-center gap-1 text-xs font-semibold text-primary hover:underline">
                        Act on this listing <ArrowRight className="size-3" aria-hidden="true" />
                      </Link>
                    </li>
                  );
                })}
              </ul>
            )}
            <Link href="/food-loss" className="mt-3 inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline">
              Food loss workspace <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          </CardContent>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader title="Quick actions" description="Everything you need for the next sale." />
        <CardContent>
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
            {[
              { href: "/listings/new", label: "List produce", detail: "Four steps, voice or typing", icon: PackagePlus },
              { href: "/quotes", label: "Review quotes", detail: "Accept, reject or counter", icon: ClipboardList },
              { href: "/orders", label: "Track orders", detail: "From reservation to delivery", icon: Wallet },
              { href: "/market-intelligence", label: "Check prices", detail: "Source and confidence for each price", icon: TrendingUp },
            ].map((action) => (
              <Link
                key={action.href}
                href={action.href}
                className="flex min-h-24 flex-col justify-between rounded-xl border border-line p-4 hover:border-primary hover:bg-forest-50/40"
              >
                <action.icon className="size-5 text-primary" aria-hidden="true" />
                <span>
                  <span className="block text-sm font-semibold text-ink">{action.label}</span>
                  <span className="block text-xs text-muted">{action.detail}</span>
                </span>
              </Link>
            ))}
          </div>
          {orders.isError ? (
            <p className="mt-3 inline-flex items-center gap-1.5 text-xs text-warning">
              <AlertTriangle className="size-3.5" aria-hidden="true" /> Order totals failed to load; the rest of the dashboard still reflects the API.
            </p>
          ) : null}
        </CardContent>
      </Card>
    </>
  );
}

export default function FarmerDashboardPage() {
  return (
    <AuthGuard roles={["farmer", "cooperative_manager"]}>
      <FarmerDashboard />
    </AuthGuard>
  );
}
