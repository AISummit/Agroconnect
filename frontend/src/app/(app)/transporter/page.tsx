"use client";

import Link from "next/link";
import { ArrowRight, CalendarClock, CheckCircle2, Truck, Weight } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { StatCard } from "@/components/ui/stat-card";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { StatusBadge, Badge } from "@/components/ui/badge";
import { SkeletonCards, SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { Button } from "@/components/ui/button";
import { useToast } from "@/components/ui/toast";
import { useAvailability, useDeliveries, useMyTransporter, useUpdateDeliveryStatus, useVehicles } from "@/lib/hooks/logistics";
import { itemsOf } from "@/lib/api/collection";
import { DELIVERY_TRANSITIONS } from "@/lib/constants";
import { errorMessage } from "@/lib/api/client";
import { formatDateTime, formatNaira, formatQuantity, titleCase } from "@/lib/utils";

function TransporterDashboard() {
  const profile = useMyTransporter();
  const vehicles = useVehicles({ per_page: 10 });
  const availability = useAvailability({ per_page: 10 });
  const deliveries = useDeliveries({ per_page: 10 });
  const update = useUpdateDeliveryStatus();
  const { toast } = useToast();

  const vehicleRows = itemsOf(vehicles.data);
  const availabilityRows = itemsOf(availability.data);
  const deliveryRows = itemsOf(deliveries.data);
  const activeDeliveries = deliveryRows.filter((d) => !["delivered", "cancelled", "failed"].includes(d.status));

  async function advance(id: string, status: string) {
    try {
      await update.mutateAsync({ id, status });
      toast({ title: `Delivery marked ${titleCase(status)}`, tone: "success" });
    } catch (err) {
      toast({ title: "Could not update delivery", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title={profile.data?.company_name ?? "Transporter dashboard"}
        description="Declare vehicles and availability, then move assigned deliveries with proof at the end."
        actions={
          <Link href="/logistics" className="inline-flex min-h-11 items-center gap-2 rounded-lg bg-primary px-4 font-semibold text-primary-ink hover:bg-primary-hover">
            <Truck className="size-4" aria-hidden="true" /> Open logistics workspace
          </Link>
        }
      />

      {profile.isError ? (
        <ErrorState error={profile.error} onRetry={() => void profile.refetch()} title="Transporter profile unavailable" compact className="mb-4" />
      ) : null}

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard label="Vehicles" value={vehicles.isLoading ? "—" : vehicleRows.length} hint={`${vehicleRows.filter((v) => v.is_active).length} active`} icon={<Truck className="size-5" />} loading={vehicles.isLoading} tone="primary" />
        <StatCard label="Availability windows" value={availability.isLoading ? "—" : availabilityRows.length} hint="Confirmed availability only" icon={<CalendarClock className="size-5" />} loading={availability.isLoading} />
        <StatCard label="Active deliveries" value={deliveries.isLoading ? "—" : activeDeliveries.length} hint="Assigned, picked up or in transit" icon={<Weight className="size-5" />} loading={deliveries.isLoading} />
        <StatCard label="Completed" value={profile.isLoading ? "—" : profile.data?.completed_deliveries ?? "—"} hint={profile.data?.rating ? `Rating ${profile.data.rating.toFixed(1)} / 5` : "From transporter profile"} icon={<CheckCircle2 className="size-5" />} loading={profile.isLoading} />
      </div>

      <Card className="mt-6">
        <CardHeader title="Deliveries" description="Advance status only along the allowed transitions." actions={<Link href="/logistics" className="text-sm font-semibold text-primary underline">Manage</Link>} />
        <CardContent>
          {deliveries.isLoading ? (
            <SkeletonTable rows={4} cols={5} />
          ) : deliveries.isError ? (
            <ErrorState error={deliveries.error} onRetry={() => void deliveries.refetch()} compact />
          ) : deliveryRows.length === 0 ? (
            <EmptyState
              title="No deliveries assigned"
              description="Keep availability updated so dispatch can assign a vehicle. Assignments appear here with tracking."
              action={<Link href="/logistics" className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 font-semibold text-primary-ink">Declare availability</Link>}
            />
          ) : (
            <TableWrap label="Deliveries">
              <THead>
                <TR>
                  <TH>Order</TH>
                  <TH>Route</TH>
                  <TH>Distance</TH>
                  <TH>Cost</TH>
                  <TH>Status</TH>
                  <TH>Actions</TH>
                </TR>
              </THead>
              <TBody>
                {deliveryRows.map((delivery) => (
                  <TR key={delivery.id}>
                    <TD><span className="font-semibold">{delivery.order_number ?? delivery.order_id.slice(0, 8)}</span></TD>
                    <TD className="max-w-56">
                      <p className="truncate text-sm">{delivery.pickup_address ?? "Pickup TBC"}</p>
                      <p className="truncate text-xs text-muted">→ {delivery.dropoff_address ?? "Drop-off TBC"}</p>
                    </TD>
                    <TD>{delivery.distance_km ? `${Math.round(delivery.distance_km)} km` : "—"}</TD>
                    <TD>{formatNaira(delivery.cost)}</TD>
                    <TD><StatusBadge status={delivery.status} /></TD>
                    <TD>
                      <div className="flex flex-wrap gap-1.5">
                        {(DELIVERY_TRANSITIONS[delivery.status] ?? []).slice(0, 2).map((next) => (
                          <Button key={next} size="sm" variant="outline" loading={update.isPending} onClick={() => advance(delivery.id, next)}>
                            {titleCase(next)}
                          </Button>
                        ))}
                        <Link href={`/logistics?delivery=${delivery.id}`} className="inline-flex items-center gap-1 px-1 text-sm font-semibold text-primary hover:underline">
                          Proof <ArrowRight className="size-3.5" aria-hidden="true" />
                        </Link>
                      </div>
                    </TD>
                  </TR>
                ))}
              </TBody>
            </TableWrap>
          )}
        </CardContent>
      </Card>

      <div className="mt-6 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Vehicles" description="Capacity is what dispatch uses for feasibility." />
          <CardContent>
            {vehicles.isLoading ? (
              <SkeletonCards count={2} />
            ) : vehicles.isError ? (
              <ErrorState error={vehicles.error} onRetry={() => void vehicles.refetch()} compact />
            ) : vehicleRows.length === 0 ? (
              <EmptyState title="No vehicles registered" description="Register a plate, capacity and refrigeration capability." />
            ) : (
              <ul className="space-y-2">
                {vehicleRows.map((vehicle) => (
                  <li key={vehicle.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
                    <div>
                      <p className="text-sm font-semibold text-ink">{vehicle.plate_number}</p>
                      <p className="text-xs text-muted">{titleCase(vehicle.vehicle_type)} · {formatQuantity(vehicle.capacity_kg, "kg")}</p>
                    </div>
                    <div className="flex gap-1.5">
                      {vehicle.refrigerated ? <Badge tone="info">Refrigerated</Badge> : null}
                      <Badge tone={vehicle.is_active ? "success" : "neutral"}>{vehicle.is_active ? "Active" : "Inactive"}</Badge>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Availability windows" description="Only confirmed windows appear to dispatch." />
          <CardContent>
            {availability.isLoading ? (
              <SkeletonCards count={2} />
            ) : availability.isError ? (
              <ErrorState error={availability.error} onRetry={() => void availability.refetch()} compact />
            ) : availabilityRows.length === 0 ? (
              <EmptyState title="No availability declared" description="Add a window so vehicles can be assigned to real orders." />
            ) : (
              <ul className="space-y-2">
                {availabilityRows.map((window) => (
                  <li key={window.id} className="rounded-lg border border-line px-3 py-2">
                    <p className="text-sm font-semibold text-ink">{window.origin_state ?? "Origin not stated"}</p>
                    <p className="text-xs text-muted">
                      From {formatDateTime(window.available_from)}
                      {window.available_to ? ` to ${formatDateTime(window.available_to)}` : ""}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-1.5">
                      <StatusBadge status={window.status} />
                      {window.destination_states?.length ? <Badge tone="outline">{window.destination_states.join(", ")}</Badge> : null}
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>
    </>
  );
}

export default function TransporterDashboardPage() {
  return (
    <AuthGuard roles={["transporter", "storage_provider"]}>
      <TransporterDashboard />
    </AuthGuard>
  );
}
