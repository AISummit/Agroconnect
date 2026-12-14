"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { ArrowLeft, MessageSquareQuote, Play, Target, XCircle } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Modal, ConfirmDialog } from "@/components/ui/modal";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useCloseDemand, useDemand, useDemandMatches, useDemandQuotes } from "@/lib/hooks/demand";
import { useRunMatches } from "@/lib/hooks/matches";
import { useCreateQuote } from "@/lib/hooks/quotes";
import { useAuth } from "@/lib/auth/auth-context";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDate, formatDateTime, formatNaira, formatQuantity, titleCase } from "@/lib/utils";

const quoteSchema = z.object({
  quantity: z.number().positive("Enter a quantity greater than zero."),
  unit_price: z.number().positive("Enter a unit price greater than zero."),
  valid_until: z.string().optional(),
  terms: z.string().max(500).optional(),
});

type QuoteValues = z.infer<typeof quoteSchema>;

export default function DemandDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params?.id;
  const demand = useDemand(id);
  const matches = useDemandMatches(id);
  const quotes = useDemandQuotes(id);
  const runMatches = useRunMatches();
  const closeDemand = useCloseDemand();
  const createQuote = useCreateQuote();
  const { user, hasPermission } = useAuth();
  const { toast } = useToast();
  const [confirmClose, setConfirmClose] = useState(false);
  const [quoteOpen, setQuoteOpen] = useState(false);

  const form = useForm<QuoteValues>({
    resolver: zodResolver(quoteSchema),
    defaultValues: { quantity: 0, unit_price: 0, valid_until: "", terms: "" },
  });

  if (demand.isLoading) {
    return (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-8 w-1/3" />
        <div className="grid gap-4 lg:grid-cols-3">
          <Skeleton className="h-64 lg:col-span-2" />
          <Skeleton className="h-64" />
        </div>
      </div>
    );
  }

  if (demand.isError || !demand.data) {
    return (
      <>
        <PageHeader title="Demand request" breadcrumbs={[{ href: "/demand", label: "Demand board" }, { label: "Request" }]} />
        <ErrorState error={demand.error} onRetry={() => void demand.refetch()} title="Could not load this demand" />
      </>
    );
  }

  const data = demand.data;
  const matchRows = itemsOf(matches.data);
  const quoteRows = itemsOf(quotes.data);
  const isOpen = data.status === "open" || data.status === "matched";

  async function run() {
    try {
      const result = await runMatches.mutateAsync({ demand_id: data.id, limit: 10 });
      toast({ title: "Matching complete", description: `${result.count ?? result.matches?.length ?? 0} matches returned.`, tone: "success" });
    } catch (err) {
      toast({ title: "Matching failed", description: errorMessage(err), tone: "error" });
    }
  }

  async function close() {
    try {
      await closeDemand.mutateAsync(data.id);
      setConfirmClose(false);
      toast({ title: "Demand closed", tone: "success" });
    } catch (err) {
      toast({ title: "Could not close the demand", description: errorMessage(err), tone: "error" });
    }
  }

  async function submitQuote(values: QuoteValues) {
    try {
      await createQuote.mutateAsync({
        demand_id: data.id,
        buyer_id: data.buyer_id,
        farmer_id: user?.id,
        quantity: values.quantity,
        unit: data.unit,
        unit_price: values.unit_price,
        valid_until: values.valid_until || undefined,
        terms: values.terms || undefined,
      });
      setQuoteOpen(false);
      form.reset();
      toast({ title: "Quote sent", description: "The buyer can now accept, reject or counter.", tone: "success" });
    } catch (err) {
      toast({ title: "Could not send the quote", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title={`${data.crop_name} — ${formatQuantity(data.quantity, data.unit)}`}
        description={`Request ${data.reference} · ${data.state ?? "state not set"}`}
        breadcrumbs={[{ href: "/demand", label: "Demand board" }, { label: data.reference }]}
        actions={
          <>
            <Link href="/demand" className="inline-flex min-h-11 items-center gap-1 rounded-lg border-2 border-line px-3 font-semibold text-ink hover:border-primary">
              <ArrowLeft className="size-4" aria-hidden="true" /> Back
            </Link>
            <Button onClick={run} loading={runMatches.isPending}>
              <Play className="size-4" aria-hidden="true" /> Run matching
            </Button>
            {hasPermission("quote:create") ? (
              <Button variant="outline" onClick={() => setQuoteOpen(true)}>
                <MessageSquareQuote className="size-4" aria-hidden="true" /> Send quote
              </Button>
            ) : null}
            {isOpen ? (
              <Button variant="danger" onClick={() => setConfirmClose(true)}>
                <XCircle className="size-4" aria-hidden="true" /> Close
              </Button>
            ) : null}
          </>
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader title="Requirement details" actions={<StatusBadge status={data.status} />} />
          <CardContent>
            <dl className="grid grid-cols-2 gap-4 sm:grid-cols-3">
              <div><dt className="text-xs uppercase tracking-wide text-muted">Quantity</dt><dd className="font-semibold">{formatQuantity(data.quantity, data.unit)}</dd></div>
              <div><dt className="text-xs uppercase tracking-wide text-muted">Fulfilled</dt><dd className="font-semibold">{formatQuantity(data.quantity_fulfilled_kg ?? 0, "kg")}</dd></div>
              <div><dt className="text-xs uppercase tracking-wide text-muted">Minimum grade</dt><dd className="font-semibold">{data.quality_grade_min ?? "Any"}</dd></div>
              <div><dt className="text-xs uppercase tracking-wide text-muted">Max unit price</dt><dd className="font-semibold">{formatNaira(data.max_unit_price)}</dd></div>
              <div><dt className="text-xs uppercase tracking-wide text-muted">Budget</dt><dd className="font-semibold">{formatNaira(data.budget_min)} – {formatNaira(data.budget_max)}</dd></div>
              <div><dt className="text-xs uppercase tracking-wide text-muted">Required by</dt><dd className="font-semibold">{formatDate(data.required_by)}</dd></div>
              <div className="col-span-2"><dt className="text-xs uppercase tracking-wide text-muted">Delivery</dt><dd className="font-semibold">{data.delivery_address ?? "—"}{data.lga ? ` · ${data.lga}` : ""}</dd></div>
              <div><dt className="text-xs uppercase tracking-wide text-muted">Recurring</dt><dd className="font-semibold">{data.is_recurring ? data.recurrence_rule ?? "Yes" : "No"}</dd></div>
            </dl>
            {data.notes ? (
              <div className="mt-4 border-t border-line pt-3">
                <h2 className="text-sm font-semibold">Buyer notes</h2>
                <p className="mt-1 whitespace-pre-line text-sm text-muted">{data.notes}</p>
              </div>
            ) : null}
            {data.is_demo ? <Badge tone="outline" className="mt-3 border-dashed">Demo data</Badge> : null}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Buyer" />
          <CardContent>
            <p className="font-semibold text-ink">{data.buyer?.business_name ?? data.buyer?.full_name ?? data.buyer_name ?? "Buyer"}</p>
            <p className="text-xs text-muted">Posted {formatDateTime(data.created_at)}</p>
            {data.buyer_id ? <p className="mt-2 text-xs text-muted">Buyer ID {data.buyer_id.slice(0, 8)}</p> : null}
          </CardContent>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader title="Matches" description={`${matchRows.length} ranked match${matchRows.length === 1 ? "" : "es"}`} actions={<Button size="sm" variant="outline" onClick={run} loading={runMatches.isPending}>Run again</Button>} />
          <CardContent>
            {matches.isLoading ? (
              <Skeleton className="h-32 w-full" />
            ) : matches.isError ? (
              <ErrorState error={matches.error} onRetry={() => void matches.refetch()} compact />
            ) : matchRows.length === 0 ? (
              <EmptyState title="No matches yet" description="Run matching to rank available listings against this request." icon={<Target className="size-6" aria-hidden="true" />} />
            ) : (
              <ul className="space-y-2">
                {matchRows.map((match) => (
                  <li key={match.id} className="rounded-lg border border-line p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div>
                        <Link href={`/marketplace/${match.listing_id}`} className="text-sm font-semibold text-primary hover:underline">
                          {match.listing?.crop_name ?? "Listing"}
                        </Link>
                        <p className="text-xs text-muted">
                          {match.listing?.quantity ? formatQuantity(match.listing.quantity, match.listing.unit) : ""}
                          {match.distance_km ? ` · ${Math.round(match.distance_km)} km` : ""}
                          {match.listing?.unit_price ? ` · ${formatNaira(match.listing.unit_price)}` : ""}
                        </p>
                      </div>
                      <Badge tone={match.score >= 75 ? "success" : "warning"}>{Math.round(match.score)}%</Badge>
                    </div>
                    {match.explanation ? <p className="mt-1 text-xs text-muted">{match.explanation}</p> : null}
                    {match.breakdown ? (
                      <p className="mt-1 text-xs text-muted">
                        {Object.entries(match.breakdown).slice(0, 4).map(([key, value]) => `${titleCase(key)}: ${typeof value === "number" ? value.toFixed(2) : String(value)}`).join(" · ")}
                      </p>
                    ) : null}
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader title="Quotes" description={`${quoteRows.length} quote${quoteRows.length === 1 ? "" : "s"} linked to this request`} actions={<Link href="/quotes" className="text-sm font-semibold text-primary underline">Quote inbox</Link>} />
          <CardContent>
            {quotes.isLoading ? (
              <Skeleton className="h-32 w-full" />
            ) : quotes.isError ? (
              <ErrorState error={quotes.error} onRetry={() => void quotes.refetch()} compact />
            ) : quoteRows.length === 0 ? (
              <EmptyState title="No quotes yet" description="Farmers who can supply this request will send quotes here." />
            ) : (
              <ul className="space-y-2">
                {quoteRows.map((quote) => (
                  <li key={quote.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line p-3">
                    <div>
                      <p className="text-sm font-semibold text-ink">{quote.reference}</p>
                      <p className="text-xs text-muted">
                        {formatQuantity(quote.quantity, quote.unit)} · {formatNaira(quote.unit_price)} / {quote.unit.replace(/_/g, " ")}
                      </p>
                    </div>
                    <StatusBadge status={quote.status} />
                  </li>
                ))}
              </ul>
            )}
          </CardContent>
        </Card>
      </div>

      <Modal
        open={quoteOpen}
        onClose={() => setQuoteOpen(false)}
        title="Send a quote"
        description={`Quote against ${data.reference} (${data.crop_name}).`}
        footer={
          <>
            <Button variant="outline" onClick={() => setQuoteOpen(false)}>Cancel</Button>
            <Button loading={createQuote.isPending} onClick={form.handleSubmit(submitQuote)}>Send quote</Button>
          </>
        }
      >
        <form onSubmit={form.handleSubmit(submitQuote)} className="space-y-3" noValidate>
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Quantity" type="number" min={0} step="0.01" required hint={`Unit: ${data.unit}`} error={form.formState.errors.quantity?.message} {...form.register("quantity", { valueAsNumber: true })} />
            <Input label="Unit price (₦)" type="number" min={0} step="0.01" required error={form.formState.errors.unit_price?.message} {...form.register("unit_price", { valueAsNumber: true })} />
          </div>
          <Input label="Valid until" type="date" optional {...form.register("valid_until")} />
          <Textarea label="Terms" optional maxLength={500} {...form.register("terms")} />
        </form>
      </Modal>

      <ConfirmDialog
        open={confirmClose}
        onClose={() => setConfirmClose(false)}
        onConfirm={close}
        title="Close this demand?"
        description="Closing stops new quotes. Existing matches and quotes remain visible."
        confirmLabel="Close demand"
        destructive
        loading={closeDemand.isPending}
      />
    </>
  );
}
