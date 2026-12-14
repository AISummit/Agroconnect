"use client";

import Link from "next/link";
import { ArrowRight, ClipboardList, FilePlus2, Package, Store, Target } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { DemandCard } from "@/components/domain/demand-card";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { StatusBadge, Badge } from "@/components/ui/badge";
import { SkeletonCards, SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";
import { useMyDemands } from "@/lib/hooks/demand";
import { useMatches, useAcceptMatch, useRejectMatch } from "@/lib/hooks/matches";
import { useOrders } from "@/lib/hooks/orders";
import { useBuyerAnalytics } from "@/lib/hooks/users";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatNaira, formatNumber, formatQuantity, titleCase } from "@/lib/utils";

function BuyerDashboard() {
  const demands = useMyDemands({ per_page: 5 });
  const matches = useMatches({ status: "proposed", per_page: 6 });
  const orders = useOrders({ per_page: 6 });
  const analytics = useBuyerAnalytics();
  const accept = useAcceptMatch();
  const reject = useRejectMatch();
  const { toast } = useToast();

  const demandRows = itemsOf(demands.data);
  const matchRows = itemsOf(matches.data);
  const orderRows = itemsOf(orders.data);
  const summary = analytics.data;
  const openOrders = orderRows.filter((o) => !["completed", "cancelled", "refunded"].includes(o.status));
  const recentSpend = orderRows.reduce((sum, o) => sum + (o.total_amount ?? 0), 0);

  async function act(id: string, action: "accept" | "reject") {
    try {
      if (action === "accept") await accept.mutateAsync(id);
      else await reject.mutateAsync(id);
      toast({ title: action === "accept" ? "Match accepted" : "Match rejected", tone: "success" });
    } catch (err) {
      toast({ title: "Could not update the match", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Buyer dashboard"
        description="Your open demand, the supply the agents matched to it, and every order in flight."
        actions={
          <>
            <Link href="/demand/new" className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 font-semibold text-primary-ink hover:bg-primary-hover">
              <FilePlus2 className="size-4" aria-hidden="true" /> New demand
            </Link>
            <Link href="/marketplace" className="inline-flex min-h-11 items-center gap-2 rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary">
              Browse supply
            </Link>
          </>
        }
      />

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Open demand" value={analytics.isLoading ? "—" : formatNumber(summary?.open_demands ?? 0)} hint={`${formatNumber(summary?.demands_total ?? 0)} requests posted in total`} icon={<ClipboardList className="size-5" />} loading={analytics.isLoading} tone="primary" />
        <StatCard label="Requested volume" value={analytics.isLoading ? "—" : formatNumber(summary?.demand_quantity_kg ?? 0, 0)} unit="kg" hint={`${formatNumber(summary?.fulfilled_quantity_kg ?? 0, 0)} kg fulfilled`} icon={<Target className="size-5" />} loading={analytics.isLoading} />
        <StatCard label="Orders in progress" value={orders.isLoading ? "—" : openOrders.length} hint={`${formatNumber(summary?.orders_completed ?? 0)} completed orders`} icon={<Package className="size-5" />} loading={orders.isLoading} />
        <StatCard label="Spend recorded" value={analytics.isLoading ? "—" : formatNaira(summary?.spend_ngn ?? 0, { compact: true })} hint={`${formatNaira(recentSpend, { compact: true })} on the ${orderRows.length} orders fetched here`} icon={<Store className="size-5" />} loading={analytics.isLoading} />
      </div>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="My open demand" description="Requests you are sourcing against." actions={<Link href="/demand" className="text-sm font-semibold text-primary underline">All demand</Link>} />
          <CardContent>
            {demands.isLoading ? (
              <SkeletonCards count={2} />
            ) : demands.isError ? (
              <ErrorState error={demands.error} onRetry={() => void demands.refetch()} compact />
            ) : demandRows.length === 0 ? (
              <EmptyState
                title="No demand yet"
                description="Post what you need — crop, grade, quantity and deadline — and let the matching agent find supply."
                action={<Link href="/demand/new" className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 font-semibold text-primary-ink">Post a request</Link>}
              />
            ) : (
              <div className="space-y-3">
                {demandRows.slice(0, 3).map((demand) => (
                  <DemandCard key={demand.id} demand={demand} />
                ))}
              </div>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Suggested matches" description="Accept to open a quote, reject to dismiss." actions={<Link href="/marketplace" className="text-sm font-semibold text-primary underline">Find more</Link>} />
          <CardContent>
            {matches.isLoading ? (
              <SkeletonTable rows={3} cols={3} />
            ) : matches.isError ? (
              <ErrorState error={matches.error} onRetry={() => void matches.refetch()} compact title="Matches unavailable" />
            ) : matchRows.length === 0 ? (
              <EmptyState title="No proposed matches" description="Run matching from a demand or wait for the next agent cycle." icon={<Target className="size-6" aria-hidden="true" />} />
            ) : (
              <ul className="space-y-3">
                {matchRows.map((match) => (
                  <li key={match.id} className="rounded-lg border border-line p-3">
                    <div className="flex flex-wrap items-start justify-between gap-2">
                      <div className="min-w-0">
                        <p className="text-sm font-semibold text-ink">
                          {match.listing?.crop_name ?? match.demand?.crop_name ?? "Matched produce"}
                        </p>
                        <p className="text-xs text-muted">
                          Score {Math.round(match.score)}
                          {match.distance_km ? ` · ${Math.round(match.distance_km)} km` : ""}
                          {match.listing?.quantity ? ` · ${formatQuantity(match.listing.quantity, match.listing.unit)}` : ""}
                        </p>
                      </div>
                      <Badge tone={match.score >= 75 ? "success" : "warning"}>{Math.round(match.score)}% fit</Badge>
                    </div>
                    {match.explanation ? <p className="mt-1 text-xs text-muted">{match.explanation}</p> : null}
                    <div className="mt-2 flex flex-wrap gap-2">
                      <Button size="sm" loading={accept.isPending} onClick={() => act(match.id, "accept")}>Accept</Button>
                      <Button size="sm" variant="outline" loading={reject.isPending} onClick={() => act(match.id, "reject")}>Reject</Button>
                      {match.listing_id ? (
                        <Link href={`/marketplace/${match.listing_id}`} className="inline-flex min-h-9 items-center text-sm font-semibold text-primary underline">
                          View listing
                        </Link>
                      ) : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-6">
        <CardHeader title="Recent orders" description="Every order is scoped to your account by the API." actions={<Link href="/orders" className="text-sm font-semibold text-primary underline">All orders</Link>} />
        <CardContent>
          {orders.isLoading ? (
            <SkeletonTable rows={4} cols={5} />
          ) : orders.isError ? (
            <ErrorState error={orders.error} onRetry={() => void orders.refetch()} compact />
          ) : orderRows.length === 0 ? (
            <EmptyState title="No orders yet" description="Accept a quote or reserve a listing to create your first order." icon={<Package className="size-6" aria-hidden="true" />} />
          ) : (
            <TableWrap label="Recent orders">
              <THead>
                <TR>
                  <TH>Order</TH>
                  <TH>Crop</TH>
                  <TH>Total</TH>
                  <TH>Status</TH>
                  <TH>Payment</TH>
                  <TH><span className="sr-only">Open</span></TH>
                </TR>
              </THead>
              <TBody>
                {orderRows.map((order) => (
                  <TR key={order.id}>
                    <TD><span className="font-semibold">{order.order_number}</span></TD>
                    <TD>{order.crop_name}</TD>
                    <TD>{formatNaira(order.total_amount)}</TD>
                    <TD><StatusBadge status={order.status} /></TD>
                    <TD><Badge tone={order.payment_status === "paid" ? "success" : "neutral"}>{titleCase(order.payment_status)}</Badge></TD>
                    <TD>
                      <Link href={`/orders/${order.id}`} className="inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline">
                        Open <ArrowRight className="size-3.5" aria-hidden="true" />
                      </Link>
                    </TD>
                  </TR>
                ))}
              </TBody>
            </TableWrap>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function BuyerDashboardPage() {
  return (
    <AuthGuard roles={["buyer", "wholesaler", "retailer", "restaurant", "cooperative_manager"]}>
      <BuyerDashboard />
    </AuthGuard>
  );
}
