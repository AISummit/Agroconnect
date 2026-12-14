"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, Leaf, ShieldCheck, Siren } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useFoodLossDashboard, useFoodLossRisks, useRunFoodLossAlerts, useVerifyRescue } from "@/lib/hooks/food-loss";
import { useAuth } from "@/lib/auth/auth-context";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { NIGERIAN_STATES } from "@/lib/constants";
import { formatNumber, formatNaira, formatQuantity, titleCase } from "@/lib/utils";
import type { FoodLossRisk, Recommendation } from "@/lib/api/types";

function recommendationsOf(risk: FoodLossRisk, key: "storage" | "buyer"): Recommendation[] {
  if (key === "storage") return risk.storage_recommendations ?? [];
  return risk.buyer_recommendations ?? [];
}

function urgencyLabel(risk: FoodLossRisk): string {
  if (typeof risk.urgency === "string") return risk.urgency;
  if (risk.urgency && typeof risk.urgency === "object") return risk.urgency.class ?? "at risk";
  return risk.urgency_class ?? "at risk";
}

function remainingHours(risk: FoodLossRisk): number | null {
  if (typeof risk.urgency === "object" && risk.urgency) return risk.urgency.remaining_usable_hours ?? null;
  return risk.remaining_usable_hours ?? risk.hours_remaining ?? null;
}

export default function FoodLossPage() {
  const [urgency, setUrgency] = useState("");
  const [state, setState] = useState("");
  const [orderId, setOrderId] = useState("");
  const { hasPermission, hasRole } = useAuth();
  const { toast } = useToast();
  const dashboard = useFoodLossDashboard({ state: state || undefined });
  const risks = useFoodLossRisks({ urgency: urgency || undefined, state: state || undefined, per_page: 20 });
  const alerts = useRunFoodLossAlerts();
  const verify = useVerifyRescue();

  const riskRows = itemsOf(risks.data);
  const totals = dashboard.data?.totals;
  const atRiskKg = dashboard.data?.at_risk_kg ?? totals?.at_risk_kg;
  const rescuedKg = dashboard.data?.rescued_kg ?? totals?.rescued_kg;
  const verifiedKg = dashboard.data?.verified_rescued_kg ?? totals?.verified_rescued_kg;
  const estimatedKg = dashboard.data?.estimated_rescued_kg ?? totals?.estimated_rescued_kg;

  async function runAlerts() {
    try {
      await alerts.mutateAsync({});
      toast({ title: "Food-loss alert run started", description: "Notifications are queued by the API.", tone: "success" });
    } catch (err) {
      toast({ title: "Could not run alerts", description: errorMessage(err), tone: "error" });
    }
  }

  async function verifyRescue() {
    if (!orderId.trim()) {
      toast({ title: "Enter an order id to verify", tone: "error" });
      return;
    }
    try {
      await verify.mutateAsync({ order_id: orderId.trim() });
      toast({ title: "Rescue verified", description: "Only a delivered order can be verified.", tone: "success" });
      setOrderId("");
    } catch (err) {
      toast({ title: "Could not verify the rescue", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Food loss"
        description="Perishability ranking with storage and buyer recommendations. A rescue is only verified after the delivery is confirmed."
        actions={
          hasPermission("risk:review") || hasRole("admin") ? (
            <Button onClick={runAlerts} loading={alerts.isPending}>
              <Siren className="size-4" aria-hidden="true" /> Run alerts
            </Button>
          ) : null
        }
      />

      {dashboard.isError ? <ErrorState error={dashboard.error} onRetry={() => void dashboard.refetch()} compact className="mb-4" title="Food-loss dashboard unavailable" /> : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="At risk" value={dashboard.isLoading ? "—" : formatNumber(atRiskKg ?? 0, 0)} unit="kg" hint="Produce inside or near its usable window" icon={<Leaf className="size-5" />} loading={dashboard.isLoading} tone="warning" />
        <StatCard label="Rescued" value={dashboard.isLoading ? "—" : formatNumber(rescuedKg ?? 0, 0)} unit="kg" hint="All recorded rescues" icon={<ShieldCheck className="size-5" />} loading={dashboard.isLoading} />
        <StatCard label="Verified rescues" value={dashboard.isLoading ? "—" : formatNumber(verifiedKg ?? 0, 0)} unit="kg" hint="Confirmed after delivery" icon={<ShieldCheck className="size-5" />} loading={dashboard.isLoading} tone="primary" />
        <StatCard label="Estimated rescues" value={dashboard.isLoading ? "—" : formatNumber(estimatedKg ?? 0, 0)} unit="kg" hint="Awaiting delivery confirmation" icon={<Leaf className="size-5" />} loading={dashboard.isLoading} />
      </div>

      <div className="mt-4 flex flex-wrap items-end gap-3 rounded-xl border border-line bg-surface-elevated p-4">
        <Select label="Urgency" value={urgency} onChange={(e) => setUrgency(e.target.value)} placeholder="Any urgency" options={["low", "medium", "high", "critical"].map((u) => ({ value: u, label: titleCase(u) }))} />
        <Select label="State" value={state} onChange={(e) => setState(e.target.value)} placeholder="All states" options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
        <Button variant="outline" onClick={() => { setUrgency(""); setState(""); }}>Clear filters</Button>
      </div>

      <Card className="mt-4">
        <CardHeader title="Urgency ranking" description="Highest spoilage risk first, with the API's own recommendations." />
        <CardContent>
          {risks.isLoading ? (
            <SkeletonTable rows={6} cols={5} />
          ) : risks.isError ? (
            <ErrorState error={risks.error} onRetry={() => void risks.refetch()} />
          ) : riskRows.length === 0 ? (
            <EmptyState title="No produce at risk" description="Nothing currently needs rescue under these filters." icon={<Leaf className="size-6" aria-hidden="true" />} />
          ) : (
            <TableWrap label="Food loss risk ranking">
              <THead>
                <TR><TH>Listing</TH><TH>Volume</TH><TH>Urgency</TH><TH>Remaining</TH><TH>Recommendations</TH><TH><span className="sr-only">Open</span></TH></TR>
              </THead>
              <TBody>
                {riskRows.map((risk) => {
                  const storageRecs = recommendationsOf(risk, "storage");
                  const buyerRecs = recommendationsOf(risk, "buyer");
                  const generic = risk.recommendations ?? [];
                  return (
                    <TR key={risk.listing_id}>
                      <TD>
                        <p className="font-semibold text-ink">{risk.crop_name ?? "Produce"}</p>
                        <p className="text-xs text-muted">{risk.reference ?? risk.listing_id.slice(0, 8)}{risk.state ? ` · ${risk.state}` : ""}</p>
                      </TD>
                      <TD>
                        {formatQuantity(risk.available_kg ?? risk.quantity_kg ?? risk.quantity, risk.unit)}
                        {risk.value_at_risk_ngn || risk.value_at_risk ? (
                          <p className="text-xs text-muted">{formatNaira(risk.value_at_risk_ngn ?? risk.value_at_risk)} at risk</p>
                        ) : null}
                      </TD>
                      <TD>
                        <Badge tone={["critical", "high"].includes(urgencyLabel(risk).toLowerCase()) ? "danger" : "warning"}>
                          {titleCase(urgencyLabel(risk))}
                        </Badge>
                      </TD>
                      <TD>{remainingHours(risk) !== null ? `${formatNumber(remainingHours(risk) ?? 0, 0)} h` : "—"}</TD>
                      <TD className="max-w-72">
                        <ul className="space-y-0.5 text-xs text-muted">
                          {storageRecs.slice(0, 1).map((rec, i) => (
                            <li key={`s-${i}`}>Storage: {rec.name ?? rec.title ?? rec.label ?? rec.detail ?? "Recommended provider"}</li>
                          ))}
                          {buyerRecs.slice(0, 1).map((rec, i) => (
                            <li key={`b-${i}`}>Buyer: {rec.name ?? rec.title ?? rec.label ?? rec.detail ?? "Recommended buyer"}</li>
                          ))}
                          {storageRecs.length === 0 && buyerRecs.length === 0
                            ? generic.slice(0, 2).map((rec, i) => <li key={`g-${i}`}>{rec.title ?? rec.label ?? rec.detail ?? "Recommendation"}</li>)
                            : null}
                          {storageRecs.length === 0 && buyerRecs.length === 0 && generic.length === 0 ? <li>No recommendation returned</li> : null}
                        </ul>
                      </TD>
                      <TD>
                        <Link href={`/marketplace/${risk.listing_id}`} className="inline-flex items-center gap-1 text-sm font-semibold text-primary hover:underline">
                          Open <ArrowRight className="size-3.5" aria-hidden="true" />
                        </Link>
                      </TD>
                    </TR>
                  );
                })}
              </TBody>
            </TableWrap>
          )}
        </CardContent>
      </Card>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Verify a rescue" description="Only delivered orders can be verified. This is the sole path to a verified rescue." />
          <CardContent className="space-y-3">
            <Input label="Order id" value={orderId} onChange={(e) => setOrderId(e.target.value)} placeholder="UUID of a delivered order" hint="Ask support if you do not have the order id." />
            <Button onClick={verifyRescue} loading={verify.isPending} disabled={!hasPermission("order:read")}>
              <ShieldCheck className="size-4" aria-hidden="true" /> Verify rescue
            </Button>
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="How rescues are counted" description="No inflated numbers." />
          <CardContent>
            <ul className="space-y-2 text-sm text-muted">
              <li className="flex gap-2"><ShieldCheck className="mt-0.5 size-4 shrink-0 text-forest-600" aria-hidden="true" /> <span><strong className="text-ink">Verified</strong> — delivery confirmed and the rescue recorded against the order.</span></li>
              <li className="flex gap-2"><Leaf className="mt-0.5 size-4 shrink-0 text-warning" aria-hidden="true" /> <span><strong className="text-ink">Estimated</strong> — a rescue was recorded but delivery is not yet confirmed.</span></li>
              <li className="flex gap-2"><Leaf className="mt-0.5 size-4 shrink-0 text-muted" aria-hidden="true" /> <span>Urgency uses perishability hours, match time and transit time; the API returns the formula it used.</span></li>
            </ul>
            {dashboard.data?.as_of ? <p className="mt-3 text-xs text-muted">Dashboard as of {dashboard.data.as_of}</p> : null}
          </CardContent>
        </Card>
      </div>
    </>
  );
}
