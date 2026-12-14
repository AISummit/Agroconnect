"use client";

import { useState } from "react";
import Link from "next/link";
import Image from "next/image";
import { useParams } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ArrowLeft, BadgeCheck, CalendarDays, MapPin, MessageSquareQuote, Sprout, Weight } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, DemoBadge, StatusBadge } from "@/components/ui/badge";
import { Modal } from "@/components/ui/modal";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useListing, useListingMatches, useListingQuality, useReserveListing } from "@/lib/hooks/listings";
import { useCreateQuote } from "@/lib/hooks/quotes";
import { useAuth } from "@/lib/auth/auth-context";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDate, formatNaira, formatPercent, formatQuantity, titleCase } from "@/lib/utils";

const quoteSchema = z.object({
  quantity: z.number().positive("Enter a quantity greater than zero."),
  unit_price: z.number().positive("Enter a unit price greater than zero."),
  valid_until: z.string().optional(),
  notes: z.string().max(500, "Keep the note under 500 characters.").optional(),
});

type QuoteValues = z.infer<typeof quoteSchema>;

export default function ListingDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params?.id;
  const listing = useListing(id);
  const matches = useListingMatches(id);
  const quality = useListingQuality(id);
  const reserve = useReserveListing();
  const createQuote = useCreateQuote();
  const { user, hasPermission } = useAuth();
  const { toast } = useToast();
  const [quoteOpen, setQuoteOpen] = useState(false);
  const [reserveOpen, setReserveOpen] = useState(false);
  const [reserveQty, setReserveQty] = useState("");
  const [activePhoto, setActivePhoto] = useState(0);

  const form = useForm<QuoteValues>({
    resolver: zodResolver(quoteSchema),
    defaultValues: { quantity: 0, unit_price: 0, valid_until: "", notes: "" },
  });

  if (listing.isLoading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-8 w-1/3" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-80 lg:col-span-2" />
          <Skeleton className="h-80" />
        </div>
      </div>
    );
  }

  if (listing.isError || !listing.data) {
    return (
      <>
        <PageHeader title="Listing" breadcrumbs={[{ href: "/marketplace", label: "Marketplace" }, { label: "Listing" }]} />
        <ErrorState error={listing.error} onRetry={() => void listing.refetch()} title={listing.error?.message?.includes("404") ? "Listing not found" : "Could not load this listing"} />
      </>
    );
  }

  const data = listing.data;
  const photos = [...(data.photos ?? []), ...(data.primary_photo_url ? [data.primary_photo_url] : [])].filter(
    (url, index, arr) => arr.indexOf(url) === index,
  );
  const matchRows = itemsOf(matches.data);
  const qualityRows = itemsOf(quality.data);
  const assessment = data.quality_assessment ?? qualityRows[0];
  const farmerName = data.farmer?.full_name ?? data.farmer?.name ?? data.farmer_name ?? "Farmer";
  const canQuote = hasPermission("quote:create");

  async function submitQuote(values: QuoteValues) {
    try {
      await createQuote.mutateAsync({
        listing_id: data.id,
        farmer_id: data.farmer_id,
        buyer_id: user?.id,
        quantity: values.quantity,
        unit: data.unit,
        unit_price: values.unit_price,
        valid_until: values.valid_until || undefined,
        notes: values.notes || undefined,
      });
      toast({ title: "Quote request sent", description: "Track it on the quotes page.", tone: "success" });
      setQuoteOpen(false);
      form.reset();
    } catch (err) {
      toast({ title: "Could not send the quote", description: errorMessage(err), tone: "error" });
    }
  }

  async function submitReserve() {
    const quantity = Number(reserveQty);
    if (!Number.isFinite(quantity) || quantity <= 0) {
      toast({ title: "Enter a quantity greater than zero", tone: "error" });
      return;
    }
    try {
      await reserve.mutateAsync({ id: data.id, quantity });
      toast({ title: "Listing reserved", description: `${formatQuantity(quantity, data.unit)} reserved.`, tone: "success" });
      setReserveOpen(false);
      setReserveQty("");
      void listing.refetch();
    } catch (err) {
      toast({ title: "Could not reserve", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title={`${data.crop_name}${data.crop_variety ? ` · ${data.crop_variety}` : ""}`}
        description={`Listing ${data.reference}${data.state ? ` · ${data.state}` : ""}${data.lga ? ` · ${data.lga}` : ""}`}
        breadcrumbs={[{ href: "/marketplace", label: "Marketplace" }, { label: data.crop_name }]}
        actions={
          <>
            <Link href="/marketplace" className="inline-flex min-h-11 items-center gap-1 rounded-lg border-2 border-line px-3 font-semibold text-ink hover:border-primary">
              <ArrowLeft className="size-4" aria-hidden="true" /> Back
            </Link>
            <Button onClick={() => setQuoteOpen(true)} disabled={!canQuote} title={canQuote ? undefined : "Your role cannot create quotes"}>
              <MessageSquareQuote className="size-4" aria-hidden="true" /> Request quote
            </Button>
            <Button variant="outline" onClick={() => setReserveOpen(true)}>
              Reserve
            </Button>
          </>
        }
      />

      <div className="grid gap-5 lg:grid-cols-3">
        <div className="lg:col-span-2">
          <Card>
            <CardContent>
              <div className="relative aspect-[16/9] w-full overflow-hidden rounded-lg bg-surface-sunken">
                {photos[activePhoto] ? (
                  <Image
                    src={photos[activePhoto]}
                    alt={`${data.crop_name} — photo ${activePhoto + 1}`}
                    fill
                    sizes="(max-width: 1024px) 100vw, 720px"
                    className="object-cover"
                    unoptimized
                    priority
                  />
                ) : (
                  <div className="flex h-full flex-col items-center justify-center gap-2 text-muted" aria-hidden="true">
                    <Sprout className="size-12 text-forest-300" />
                    <p className="text-sm">No photo uploaded for this listing</p>
                  </div>
                )}
              </div>
              {photos.length > 1 ? (
                <div className="mt-2 flex gap-2 overflow-x-auto" role="tablist" aria-label="Listing photos">
                  {photos.map((photo, index) => (
                    <button
                      key={photo}
                      type="button"
                      role="tab"
                      aria-selected={index === activePhoto}
                      aria-label={`Photo ${index + 1}`}
                      onClick={() => setActivePhoto(index)}
                      className={`relative size-16 shrink-0 overflow-hidden rounded-lg border-2 ${index === activePhoto ? "border-primary" : "border-line"}`}
                    >
                      <Image src={photo} alt="" fill sizes="64px" className="object-cover" unoptimized />
                    </button>
                  ))}
                </div>
              ) : null}

              <dl className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-4">
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Quantity</dt>
                  <dd className="mt-0.5 inline-flex items-center gap-1 font-semibold text-ink">
                    <Weight className="size-4 text-muted" aria-hidden="true" />
                    {formatQuantity(data.quantity, data.unit)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Unit price</dt>
                  <dd className="mt-0.5 font-semibold text-ink">{formatNaira(data.unit_price)}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Grade</dt>
                  <dd className="mt-0.5 font-semibold text-ink">{data.quality_grade ?? "Not graded"}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Location</dt>
                  <dd className="mt-0.5 inline-flex items-center gap-1 font-semibold text-ink">
                    <MapPin className="size-4 text-muted" aria-hidden="true" />
                    {data.state ?? "—"}{data.lga ? ` · ${data.lga}` : ""}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Harvested</dt>
                  <dd className="mt-0.5 inline-flex items-center gap-1 text-ink">
                    <CalendarDays className="size-4 text-muted" aria-hidden="true" />
                    {formatDate(data.harvest_date)}
                  </dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Available</dt>
                  <dd className="mt-0.5 text-ink">{formatDate(data.available_from)} – {formatDate(data.available_until)}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Reserved</dt>
                  <dd className="mt-0.5 text-ink">{formatQuantity(data.quantity_reserved ?? 0, data.unit)}</dd>
                </div>
                <div>
                  <dt className="text-xs uppercase tracking-wide text-muted">Status</dt>
                  <dd className="mt-0.5"><StatusBadge status={data.status} /></dd>
                </div>
              </dl>

              {data.description ? (
                <div className="mt-4 border-t border-line pt-3">
                  <h2 className="text-sm font-semibold text-ink">Farmer notes</h2>
                  <p className="mt-1 whitespace-pre-line text-sm text-muted">{data.description}</p>
                </div>
              ) : null}
              <div className="mt-3 flex flex-wrap gap-1.5">
                {data.is_demo ? <DemoBadge /> : null}
                {(data.risk_flags ?? []).map((flag) => (
                  <Badge key={flag} tone="warning">{titleCase(flag)}</Badge>
                ))}
              </div>
            </CardContent>
          </Card>

          <Card className="mt-5">
            <CardHeader title="Quality" description="Automated or heuristic assessment, labelled by method." />
            <CardContent>
              {quality.isLoading ? (
                <Skeleton className="h-24 w-full" />
              ) : assessment ? (
                <div className="grid gap-3 sm:grid-cols-2">
                  <div>
                    <p className="text-xs uppercase tracking-wide text-muted">Suggested grade</p>
                    <p className="text-2xl font-display font-semibold text-ink">{assessment.grade_suggestion ?? "—"}</p>
                  </div>
                  <div>
                    <p className="text-xs uppercase tracking-wide text-muted">Confidence</p>
                    <p className="text-2xl font-display font-semibold text-ink">{formatPercent(assessment.confidence)}</p>
                  </div>
                  <div className="sm:col-span-2">
                    <p className="text-xs uppercase tracking-wide text-muted">Method</p>
                    <p className="text-sm text-ink">
                      {titleCase(assessment.method)} · assessed by {assessment.assessed_by}
                      {assessment.is_demo ? " · demo heuristic" : ""}
                    </p>
                    {assessment.damage_detected ? (
                      <p className="mt-1 text-sm font-semibold text-danger">Damage detected: {assessment.damage_notes ?? "see indicators"}</p>
                    ) : null}
                    {assessment.shelf_life_estimate_days !== undefined && assessment.shelf_life_estimate_days !== null ? (
                      <p className="mt-1 text-sm text-muted">Estimated shelf life: {assessment.shelf_life_estimate_days} days</p>
                    ) : null}
                  </div>
                </div>
              ) : quality.isError ? (
                <ErrorState error={quality.error} onRetry={() => void quality.refetch()} compact title="Quality assessment unavailable" />
              ) : (
                <EmptyState title="No quality assessment" description="Run an assessment from the quality endpoints to see grade guidance." />
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-5">
          <Card>
            <CardHeader title="Farmer" />
            <CardContent>
              <div className="flex items-center gap-3">
                <span className="flex size-12 items-center justify-center rounded-full bg-forest-100 font-display text-lg font-semibold text-forest-800" aria-hidden="true">
                  {farmerName.slice(0, 1)}
                </span>
                <div className="min-w-0">
                  <p className="truncate font-semibold text-ink">{farmerName}</p>
                  <p className="text-xs text-muted">
                    {data.farmer?.verification_status === "verified" ? (
                      <span className="inline-flex items-center gap-1 text-forest-700"><BadgeCheck className="size-3.5" aria-hidden="true" /> Verified farmer</span>
                    ) : (
                      `Verification ${data.farmer?.verification_status ?? "unknown"}`
                    )}
                  </p>
                </div>
              </div>
              <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
                <div>
                  <dt className="text-xs text-muted">Reliability</dt>
                  <dd className="font-semibold text-ink">{formatPercent(data.farmer?.reliability_score)}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Rating</dt>
                  <dd className="font-semibold text-ink">{data.farmer?.rating ? `${data.farmer.rating.toFixed(1)} / 5` : "—"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Completed orders</dt>
                  <dd className="font-semibold text-ink">{data.farmer?.total_completed_orders ?? "—"}</dd>
                </div>
                <div>
                  <dt className="text-xs text-muted">Experience</dt>
                  <dd className="font-semibold text-ink">{data.farmer?.years_experience ? `${data.farmer.years_experience} yrs` : "—"}</dd>
                </div>
              </dl>
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Match panel" description="Supply-demand matches scored by the matching agent." />
            <CardContent>
              {matches.isLoading ? (
                <Skeleton className="h-24 w-full" />
              ) : matches.isError ? (
                <ErrorState error={matches.error} onRetry={() => void matches.refetch()} compact title="Matches unavailable" />
              ) : matchRows.length === 0 ? (
                <EmptyState title="No matches yet" description="Run matching to rank this listing against open demand." />
              ) : (
                <ul className="space-y-3">
                  {matchRows.slice(0, 4).map((match) => (
                    <li key={match.id} className="rounded-lg border border-line p-2.5">
                      <div className="flex items-center justify-between gap-2">
                        <p className="text-sm font-semibold text-ink">{match.demand?.crop_name ?? "Demand match"}</p>
                        <Badge tone={match.score >= 75 ? "success" : "warning"}>{Math.round(match.score)}</Badge>
                      </div>
                      <p className="text-xs text-muted">
                        {match.demand?.quantity ? formatQuantity(match.demand.quantity, match.demand.unit) : "Quantity not returned"}
                        {match.distance_km ? ` · ${Math.round(match.distance_km)} km` : ""}
                      </p>
                      {match.demand_id ? (
                        <Link href={`/demand/${match.demand_id}`} className="mt-1 inline-block text-xs font-semibold text-primary hover:underline">
                          Open demand
                        </Link>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
            </CardContent>
          </Card>
        </div>
      </div>

      <Modal
        open={quoteOpen}
        onClose={() => setQuoteOpen(false)}
        title="Request a quote"
        description={`Send a quote request for ${data.crop_name} (${data.reference}).`}
        footer={
          <>
            <Button variant="outline" onClick={() => setQuoteOpen(false)}>Cancel</Button>
            <Button loading={createQuote.isPending} onClick={form.handleSubmit(submitQuote)}>Send request</Button>
          </>
        }
      >
        <form onSubmit={form.handleSubmit(submitQuote)} className="space-y-3" noValidate>
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Quantity" type="number" step="0.01" min={0} required hint={`Unit: ${data.unit}`} error={form.formState.errors.quantity?.message} {...form.register("quantity", { valueAsNumber: true })} />
            <Input label="Your unit price (₦)" type="number" step="0.01" min={0} required error={form.formState.errors.unit_price?.message} {...form.register("unit_price", { valueAsNumber: true })} />
          </div>
          <Input label="Valid until" type="date" optional error={form.formState.errors.valid_until?.message} {...form.register("valid_until")} />
          <Textarea label="Notes" optional maxLength={500} error={form.formState.errors.notes?.message} {...form.register("notes")} />
          <p className="text-xs text-muted">
            The farmer must accept before an order is created. Quote status and history are visible on the quotes page.
          </p>
        </form>
      </Modal>

      <Modal
        open={reserveOpen}
        onClose={() => setReserveOpen(false)}
        title="Reserve this listing"
        description="Reservation reduces the available quantity immediately. The API validates the remaining stock."
        size="sm"
        footer={
          <>
            <Button variant="outline" onClick={() => setReserveOpen(false)}>Cancel</Button>
            <Button loading={reserve.isPending} onClick={submitReserve}>Reserve</Button>
          </>
        }
      >
        <Input
          label="Quantity to reserve"
          type="number"
          min={0}
          step="0.01"
          required
          hint={`Available: ${formatQuantity(data.quantity, data.unit)}`}
          value={reserveQty}
          onChange={(e) => setReserveQty(e.target.value)}
        />
      </Modal>
    </>
  );
}
