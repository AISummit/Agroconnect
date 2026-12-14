"use client";

import { Suspense, useMemo, useState } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Calculator, MapPin, PackageCheck, Plus, Snowflake, Truck, Warehouse } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Modal } from "@/components/ui/modal";
import { FileDrop } from "@/components/ui/file-drop";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import {
  useAvailability,
  useAvailableVehicles,
  useCreateAvailability,
  useCreateVehicle,
  useDeliveries,
  useLogisticsEstimate,
  useStorageProviders,
  useUpdateDeliveryStatus,
  useUploadDeliveryProof,
  useVehicles,
} from "@/lib/hooks/logistics";
import { useAuth } from "@/lib/auth/auth-context";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { DELIVERY_TRANSITIONS, NIGERIAN_STATES } from "@/lib/constants";
import { formatDateTime, formatNaira, formatNumber, formatQuantity, titleCase } from "@/lib/utils";
import type { LogisticsEstimate } from "@/lib/api/types";

function LogisticsContent() {
  const params = useSearchParams();
  const focusDelivery = params.get("delivery");
  const { hasPermission, hasRole, user } = useAuth();
  const { toast } = useToast();

  const vehicles = useVehicles({ per_page: 20 });
  const availability = useAvailability({ per_page: 20 });
  const deliveries = useDeliveries({ per_page: 20 });
  const storage = useStorageProviders({ per_page: 10 });
  const createVehicle = useCreateVehicle();
  const createAvailability = useCreateAvailability();
  const estimate = useLogisticsEstimate();
  const updateStatus = useUpdateDeliveryStatus();
  const uploadProof = useUploadDeliveryProof();

  const [vehicleOpen, setVehicleOpen] = useState(false);
  const [availabilityOpen, setAvailabilityOpen] = useState(false);
  const [proofFor, setProofFor] = useState<string | null>(focusDelivery);
  const [proofFile, setProofFile] = useState<File[]>([]);
  const [signature, setSignature] = useState("");
  const [proofNotes, setProofNotes] = useState("");
  const [estimateResult, setEstimateResult] = useState<LogisticsEstimate | null>(null);

  const [plate, setPlate] = useState("");
  const [vehicleType, setVehicleType] = useState("pickup");
  const [capacity, setCapacity] = useState("");
  const [refrigerated, setRefrigerated] = useState(false);

  const [availabilityVehicle, setAvailabilityVehicle] = useState("");
  const [availableFrom, setAvailableFrom] = useState("");
  const [availableTo, setAvailableTo] = useState("");
  const [originState, setOriginState] = useState("Kwara");
  const [destinations, setDestinations] = useState("");

  const [pickupState, setPickupState] = useState("Kwara");
  const [dropoffState, setDropoffState] = useState("Oyo");
  const [weight, setWeight] = useState("");
  const [refrigeratedJob, setRefrigeratedJob] = useState(false);

  const vehicleRows = itemsOf(vehicles.data);
  const availabilityRows = itemsOf(availability.data);
  const deliveryRows = itemsOf(deliveries.data);
  const storageRows = itemsOf(storage.data);
  const canManage = hasPermission("logistics:manage") || hasRole("admin");

  const availableQuery = useMemo(
    () => ({ required_on: availableFrom || undefined, origin_state: originState || undefined, weight_kg: weight || undefined }),
    [availableFrom, originState, weight],
  );
  const available = useAvailableVehicles(availableQuery, Boolean(availableFrom || weight));

  async function submitVehicle() {
    const capacityKg = Number(capacity);
    if (!plate.trim() || !Number.isFinite(capacityKg) || capacityKg <= 0) {
      toast({ title: "Plate and capacity are required", tone: "error" });
      return;
    }
    try {
      await createVehicle.mutateAsync({ plate_number: plate.trim().toUpperCase(), vehicle_type: vehicleType, capacity_kg: capacityKg, refrigerated });
      toast({ title: "Vehicle registered", tone: "success" });
      setVehicleOpen(false);
      setPlate("");
      setCapacity("");
      setRefrigerated(false);
    } catch (err) {
      toast({ title: "Could not register the vehicle", description: errorMessage(err), tone: "error" });
    }
  }

  async function submitAvailability() {
    if (!availabilityVehicle || !availableFrom) {
      toast({ title: "Choose a vehicle and a start time", tone: "error" });
      return;
    }
    try {
      await createAvailability.mutateAsync({
        vehicle_id: availabilityVehicle,
        available_from: new Date(availableFrom).toISOString(),
        available_to: availableTo ? new Date(availableTo).toISOString() : undefined,
        origin_state: originState || undefined,
        destination_states: destinations ? destinations.split(",").map((s) => s.trim()).filter(Boolean) : undefined,
      });
      toast({ title: "Availability declared", description: "Only confirmed windows are shown to dispatch.", tone: "success" });
      setAvailabilityOpen(false);
    } catch (err) {
      toast({ title: "Could not save availability", description: errorMessage(err), tone: "error" });
    }
  }

  async function runEstimate() {
    const weightKg = Number(weight);
    if (!Number.isFinite(weightKg) || weightKg <= 0) {
      toast({ title: "Enter a weight in kilograms", tone: "error" });
      return;
    }
    try {
      const result = await estimate.mutateAsync({ pickup_state: pickupState, dropoff_state: dropoffState, weight_kg: weightKg, refrigerated: refrigeratedJob });
      setEstimateResult(result);
    } catch (err) {
      toast({ title: "Estimate failed", description: errorMessage(err), tone: "error" });
    }
  }

  async function advance(id: string, status: string) {
    try {
      await updateStatus.mutateAsync({ id, status });
      toast({ title: `Delivery ${titleCase(status)}`, tone: "success" });
    } catch (err) {
      toast({ title: "Could not update delivery", description: errorMessage(err), tone: "error" });
    }
  }

  async function submitProof() {
    if (!proofFor || proofFile.length === 0 || !signature.trim()) {
      toast({ title: "A photo and a signature name are required", tone: "error" });
      return;
    }
    try {
      await uploadProof.mutateAsync({ id: proofFor, file: proofFile[0], signature_name: signature.trim(), notes: proofNotes || undefined });
      toast({ title: "Proof of delivery uploaded", tone: "success" });
      setProofFor(null);
      setProofFile([]);
      setSignature("");
      setProofNotes("");
    } catch (err) {
      toast({ title: "Could not upload proof", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Logistics"
        description="Estimate cost, declare availability, move deliveries and record proof. Estimates never claim vehicle availability."
        actions={
          canManage ? (
            <>
              <Button onClick={() => setVehicleOpen(true)}><Plus className="size-4" aria-hidden="true" /> Add vehicle</Button>
              <Button variant="outline" onClick={() => setAvailabilityOpen(true)}><Truck className="size-4" aria-hidden="true" /> Declare availability</Button>
            </>
          ) : (
            <Link href="/orders" className="inline-flex min-h-11 items-center rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary">View orders</Link>
          )
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Delivery estimate" description="Distance and rule-based cost breakdown with provenance." />
          <CardContent className="space-y-3">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Select label="Pickup state" value={pickupState} onChange={(e) => setPickupState(e.target.value)} options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
              <Select label="Drop-off state" value={dropoffState} onChange={(e) => setDropoffState(e.target.value)} options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
              <Input label="Weight (kg)" type="number" min={0} value={weight} onChange={(e) => setWeight(e.target.value)} />
              <div className="flex items-end">
                <Button onClick={runEstimate} loading={estimate.isPending} fullWidth><Calculator className="size-4" aria-hidden="true" /> Estimate</Button>
              </div>
            </div>
            <label className="flex items-center gap-2 text-sm text-ink">
              <input type="checkbox" checked={refrigeratedJob} onChange={(e) => setRefrigeratedJob(e.target.checked)} className="size-4 accent-forest-600" />
              <Snowflake className="size-4 text-info" aria-hidden="true" /> Refrigerated transport required
            </label>
            {estimate.isError ? <ErrorState error={estimate.error} compact title="Estimate failed" /> : null}
            {estimateResult ? (
              <div className="rounded-xl border border-line bg-surface p-3" aria-live="polite">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <p className="text-lg font-display font-semibold text-ink">
                    {formatNaira(estimateResult.cost)}
                    {estimateResult.currency ? <span className="ml-1 text-xs font-sans font-medium text-muted">{estimateResult.currency}</span> : null}
                  </p>
                  {estimateResult.distance_km !== undefined ? <Badge tone="info">{formatNumber(estimateResult.distance_km, 1)} km</Badge> : null}
                  {estimateResult.is_estimate ? <Badge tone="warning">Estimate</Badge> : <Badge tone="success">Rule-based</Badge>}
                </div>
                <p className="mt-1 text-xs text-muted">This is a cost estimate, not a confirmed vehicle assignment.</p>
                {estimateResult.breakdown ? (
                  <dl className="mt-2 grid grid-cols-2 gap-1 text-sm">
                    {Object.entries(estimateResult.breakdown).map(([key, value]) => (
                      <div key={key} className="flex justify-between gap-2 border-b border-line py-0.5">
                        <dt className="text-muted">{titleCase(key)}</dt>
                        <dd className="font-medium text-ink">{typeof value === "number" ? formatNaira(value) : String(value)}</dd>
                      </div>
                    ))}
                  </dl>
                ) : null}
                {estimateResult.provenance ? (
                  <p className="mt-2 text-xs text-muted">Provenance: {Array.isArray(estimateResult.provenance) ? estimateResult.provenance.join(" · ") : String(estimateResult.provenance)}</p>
                ) : null}
                {estimateResult.notes ? <p className="mt-1 text-xs text-muted">{estimateResult.notes}</p> : null}
              </div>
            ) : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Available vehicles" description="Confirmed availability only." />
          <CardContent>
            <div className="space-y-2">
              <Input label="Required on" type="date" value={availableFrom} onChange={(e) => setAvailableFrom(e.target.value)} />
              <Select label="Origin state" value={originState} onChange={(e) => setOriginState(e.target.value)} options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
            </div>
            {available.isLoading ? (
              <Skeleton className="mt-2 h-20 w-full" />
            ) : available.isError ? (
              <ErrorState error={available.error} onRetry={() => void available.refetch()} compact title="Availability search failed" />
            ) : itemsOf(available.data).length === 0 ? (
              <p className="mt-2 text-sm text-muted">{availableFrom ? "No confirmed vehicles for that window." : "Set a date to search confirmed availability."}</p>
            ) : (
              <ul className="mt-2 space-y-2">
                {itemsOf(available.data).slice(0, 4).map((vehicle) => (
                  <li key={vehicle.id} className="rounded-lg border border-line p-2 text-sm">
                    <p className="font-semibold text-ink">{vehicle.plate_number}</p>
                    <p className="text-xs text-muted">
                      {formatQuantity(vehicle.capacity_kg, "kg")}
                      {vehicle.refrigerated ? " · refrigerated" : ""}
                      {vehicle.distance_km ? ` · ${Math.round(vehicle.distance_km)} km` : ""}
                    </p>
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader title="Deliveries" description="Advance status and upload proof. Proof is required before a buyer confirms." />
        <CardContent>
          {deliveries.isLoading ? (
            <Skeleton className="h-40 w-full" />
          ) : deliveries.isError ? (
            <ErrorState error={deliveries.error} onRetry={() => void deliveries.refetch()} />
          ) : deliveryRows.length === 0 ? (
            <EmptyState title="No deliveries" description="Deliveries appear after dispatch assigns a vehicle to an order." icon={<Truck className="size-6" aria-hidden="true" />} />
          ) : (
            <TableWrap label="Deliveries">
              <THead><TR><TH>Order</TH><TH>Route</TH><TH>Cost</TH><TH>Status</TH><TH>ETA</TH><TH>Actions</TH></TR></THead>
              <TBody>
                {deliveryRows.map((delivery) => (
                  <TR key={delivery.id}>
                    <TD><span className="font-semibold">{delivery.order_number ?? delivery.order_id.slice(0, 8)}</span></TD>
                    <TD className="max-w-64">
                      <p className="truncate text-sm">{delivery.pickup_address ?? "Pickup TBC"}</p>
                      <p className="truncate text-xs text-muted">→ {delivery.dropoff_address ?? "Drop-off TBC"}</p>
                    </TD>
                    <TD>{formatNaira(delivery.cost)}</TD>
                    <TD><StatusBadge status={delivery.status} /></TD>
                    <TD>{formatDateTime(delivery.eta)}</TD>
                    <TD>
                      <div className="flex flex-wrap gap-1.5">
                        {(DELIVERY_TRANSITIONS[delivery.status] ?? []).slice(0, 2).map((next) => (
                          <Button key={next} size="sm" variant="outline" onClick={() => advance(delivery.id, next)} loading={updateStatus.isPending}>
                            {titleCase(next)}
                          </Button>
                        ))}
                        <Button size="sm" variant="ghost" onClick={() => setProofFor(delivery.id)}>
                          <PackageCheck className="size-3.5" aria-hidden="true" /> Proof
                        </Button>
                      </div>
                    </TD>
                  </TR>
                ))}
              </TBody>
            </TableWrap>
          )}
        </CardContent>
      </Card>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Fleet" description="Vehicles registered to your transporter account." actions={canManage ? <Button size="sm" variant="outline" onClick={() => setVehicleOpen(true)}>Add</Button> : null} />
          <CardContent>
            {vehicles.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : vehicles.isError ? (
              <ErrorState error={vehicles.error} onRetry={() => void vehicles.refetch()} compact />
            ) : vehicleRows.length === 0 ? (
              <EmptyState title="No vehicles" description={canManage ? "Register a vehicle to receive assignments." : "No vehicles registered."} icon={<Truck className="size-6" aria-hidden="true" />} />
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
          <CardHeader title="Availability windows" description="Confirmed windows shown to dispatch." actions={canManage ? <Button size="sm" variant="outline" onClick={() => setAvailabilityOpen(true)}>Add</Button> : null} />
          <CardContent>
            {availability.isLoading ? (
              <Skeleton className="h-24 w-full" />
            ) : availability.isError ? (
              <ErrorState error={availability.error} onRetry={() => void availability.refetch()} compact />
            ) : availabilityRows.length === 0 ? (
              <EmptyState title="No availability" description="Declare a window so your vehicles can be assigned." />
            ) : (
              <ul className="space-y-2">
                {availabilityRows.map((window) => (
                  <li key={window.id} className="rounded-lg border border-line px-3 py-2">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm font-semibold text-ink">{window.origin_state ?? "Origin not stated"}</p>
                      <StatusBadge status={window.status} />
                    </div>
                    <p className="text-xs text-muted">
                      {formatDateTime(window.available_from)}{window.available_to ? ` → ${formatDateTime(window.available_to)}` : ""}
                    </p>
                    {window.vehicle ? <p className="text-xs text-muted">Vehicle {window.vehicle.plate_number}</p> : null}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <Card className="mt-4">
        <CardHeader title="Storage providers" description="Cold and ambient capacity. Reservation is confirmed by the API." />
        <CardContent>
          {storage.isLoading ? (
            <Skeleton className="h-24 w-full" />
          ) : storage.isError ? (
            <ErrorState error={storage.error} onRetry={() => void storage.refetch()} compact />
          ) : storageRows.length === 0 ? (
            <EmptyState title="No storage providers" description="Storage listings will appear here once providers register." icon={<Warehouse className="size-6" aria-hidden="true" />} />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              {storageRows.map((provider) => (
                <div key={provider.id} className="rounded-lg border border-line p-3">
                  <div className="flex items-start justify-between gap-2">
                    <p className="text-sm font-semibold text-ink">{provider.name}</p>
                    <Badge tone={provider.verified ? "success" : "warning"}>{provider.verified ? "Verified" : "Unverified"}</Badge>
                  </div>
                  <p className="mt-1 inline-flex items-center gap-1 text-xs text-muted">
                    <MapPin className="size-3.5" aria-hidden="true" /> {provider.state}{provider.lga ? ` · ${provider.lga}` : ""}
                  </p>
                  <p className="mt-1 text-xs text-muted">
                    Available {formatQuantity(provider.available_capacity_kg, "kg")} of {formatQuantity(provider.capacity_kg, "kg")}
                    {provider.temperature_controlled ? " · temperature controlled" : ""}
                  </p>
                  {provider.price_per_kg_day !== null && provider.price_per_kg_day !== undefined ? (
                    <p className="mt-1 text-xs text-muted">{formatNaira(provider.price_per_kg_day)} / kg / day</p>
                  ) : null}
                </div>
              ))}
            </div>
          )}
        </CardContent>
      </Card>

      <Modal
        open={vehicleOpen}
        onClose={() => setVehicleOpen(false)}
        title="Register a vehicle"
        description="Dispatch uses capacity and refrigeration to check feasibility."
        footer={<><Button variant="outline" onClick={() => setVehicleOpen(false)}>Cancel</Button><Button onClick={submitVehicle} loading={createVehicle.isPending}>Save vehicle</Button></>}
      >
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Plate number" required value={plate} onChange={(e) => setPlate(e.target.value)} />
          <Select label="Vehicle type" value={vehicleType} onChange={(e) => setVehicleType(e.target.value)} options={[
            { value: "pickup", label: "Pickup" },
            { value: "van", label: "Van" },
            { value: "truck", label: "Truck" },
            { value: "lorry", label: "Lorry" },
            { value: "motorcycle", label: "Motorcycle" },
          ]} />
          <Input label="Capacity (kg)" type="number" min={0} required value={capacity} onChange={(e) => setCapacity(e.target.value)} />
          <label className="flex items-center gap-2 text-sm sm:col-span-2">
            <input type="checkbox" checked={refrigerated} onChange={(e) => setRefrigerated(e.target.checked)} className="size-4 accent-forest-600" />
            Refrigerated
          </label>
        </div>
      </Modal>

      <Modal
        open={availabilityOpen}
        onClose={() => setAvailabilityOpen(false)}
        title="Declare availability"
        description="Only confirmed windows are shown to dispatch."
        footer={<><Button variant="outline" onClick={() => setAvailabilityOpen(false)}>Cancel</Button><Button onClick={submitAvailability} loading={createAvailability.isPending}>Save window</Button></>}
      >
        <div className="space-y-3">
          <Select label="Vehicle" required placeholder="Choose a vehicle" value={availabilityVehicle} onChange={(e) => setAvailabilityVehicle(e.target.value)} options={vehicleRows.map((v) => ({ value: v.id, label: `${v.plate_number} · ${formatNumber(v.capacity_kg)} kg` }))} />
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Available from" type="datetime-local" required value={availableFrom} onChange={(e) => setAvailableFrom(e.target.value)} />
            <Input label="Available to" type="datetime-local" optional value={availableTo} onChange={(e) => setAvailableTo(e.target.value)} />
          </div>
          <Select label="Origin state" value={originState} onChange={(e) => setOriginState(e.target.value)} options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
          <Input label="Destination states" optional value={destinations} onChange={(e) => setDestinations(e.target.value)} hint="Comma separated, e.g. Oyo, Lagos" />
          {user?.state ? <p className="text-xs text-muted">Your profile state is {user.state}.</p> : null}
        </div>
      </Modal>

      <Modal
        open={!!proofFor}
        onClose={() => setProofFor(null)}
        title="Proof of delivery"
        description="A photo and the receiving person's name are required."
        footer={<><Button variant="outline" onClick={() => setProofFor(null)}>Cancel</Button><Button onClick={submitProof} loading={uploadProof.isPending}>Upload proof</Button></>}
      >
        <div className="space-y-3">
          <FileDrop label="Delivery photo" files={proofFile} onFilesChange={setProofFile} maxSizeMb={5} />
          <Input label="Received by (signature name)" required value={signature} onChange={(e) => setSignature(e.target.value)} />
          <Input label="Notes" optional value={proofNotes} onChange={(e) => setProofNotes(e.target.value)} />
        </div>
      </Modal>
    </>
  );
}

export default function LogisticsPage() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <LogisticsContent />
    </Suspense>
  );
}
