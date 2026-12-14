"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowLeftRight, Check, History, MessageSquareQuote, X } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { StatusBadge } from "@/components/ui/badge";
import { Modal, ConfirmDialog } from "@/components/ui/modal";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Select } from "@/components/ui/select";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useAcceptQuote, useCounterQuote, useQuoteHistory, useQuotes, useRejectQuote } from "@/lib/hooks/quotes";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDate, formatDateTime, formatNaira, formatQuantity, titleCase } from "@/lib/utils";
import type { Quote } from "@/lib/api/types";

export default function QuotesPage() {
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const quotes = useQuotes({ status: status || undefined, page, per_page: 15 });
  const accept = useAcceptQuote();
  const reject = useRejectQuote();
  const counter = useCounterQuote();
  const { toast } = useToast();

  const [accepting, setAccepting] = useState<Quote | null>(null);
  const [rejecting, setRejecting] = useState<Quote | null>(null);
  const [rejectReason, setRejectReason] = useState("");
  const [countering, setCountering] = useState<Quote | null>(null);
  const [counterPrice, setCounterPrice] = useState("");
  const [counterQty, setCounterQty] = useState("");
  const [counterNote, setCounterNote] = useState("");
  const [historyFor, setHistoryFor] = useState<Quote | null>(null);
  const history = useQuoteHistory(historyFor?.id ?? null);

  const rows = itemsOf(quotes.data);
  const metaPage = metaOf(quotes.data);

  async function doAccept() {
    if (!accepting) return;
    try {
      await accept.mutateAsync(accepting.id);
      toast({ title: "Quote accepted", description: "An order can now be created from it.", tone: "success" });
      setAccepting(null);
    } catch (err) {
      toast({ title: "Could not accept the quote", description: errorMessage(err), tone: "error" });
    }
  }

  async function doReject() {
    if (!rejecting) return;
    try {
      await reject.mutateAsync({ id: rejecting.id, reason: rejectReason || undefined });
      toast({ title: "Quote rejected", tone: "success" });
      setRejecting(null);
      setRejectReason("");
    } catch (err) {
      toast({ title: "Could not reject the quote", description: errorMessage(err), tone: "error" });
    }
  }

  async function doCounter() {
    if (!countering) return;
    const price = Number(counterPrice);
    if (!Number.isFinite(price) || price <= 0) {
      toast({ title: "Enter a counter price greater than zero", tone: "error" });
      return;
    }
    try {
      await counter.mutateAsync({
        id: countering.id,
        unit_price: price,
        quantity: counterQty ? Number(counterQty) : undefined,
        note: counterNote || undefined,
      });
      toast({ title: "Counter offer sent", description: "A child quote was created and linked to the original.", tone: "success" });
      setCountering(null);
      setCounterPrice("");
      setCounterQty("");
      setCounterNote("");
    } catch (err) {
      toast({ title: "Could not send the counter offer", description: errorMessage(err), tone: "error" });
    }
  }

  function openCounter(quote: Quote) {
    setCountering(quote);
    setCounterPrice(String(quote.unit_price ?? ""));
    setCounterQty("");
    setCounterNote("");
  }

  return (
    <>
      <PageHeader
        title="Quotes"
        description="Negotiate in one place: accept, reject or counter. Every counter offer is a child quote, so the history stays intact."
        actions={<Link href="/marketplace" className="inline-flex min-h-11 items-center rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary">Find supply</Link>}
      />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Select
            label="Status"
            value={status}
            onChange={(e) => { setStatus(e.target.value); setPage(1); }}
            placeholder="All statuses"
            options={["draft", "sent", "countered", "accepted", "rejected", "expired"].map((s) => ({ value: s, label: titleCase(s) }))}
          />
          <div className="flex items-end">
            <Button variant="outline" fullWidth onClick={() => { setStatus(""); setPage(1); }}>Clear filter</Button>
          </div>
        </CardContent>
      </Card>

      <div aria-live="polite" className="mb-2 text-sm text-muted">
        {quotes.isFetching && !quotes.isLoading ? "Refreshing…" : metaPage ? `${metaPage.total} quote${metaPage.total === 1 ? "" : "s"}` : ""}
      </div>

      {quotes.isLoading ? (
        <SkeletonTable rows={6} cols={6} />
      ) : quotes.isError ? (
        <ErrorState error={quotes.error} onRetry={() => void quotes.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No quotes"
          description="Quotes appear when a buyer requests one from a listing or a farmer quotes against a demand."
          icon={<MessageSquareQuote className="size-6" aria-hidden="true" />}
        />
      ) : (
        <TableWrap label="Quotes">
          <THead>
            <TR>
              <TH>Quote</TH>
              <TH>Quantity</TH>
              <TH>Unit price</TH>
              <TH>Total</TH>
              <TH>Valid until</TH>
              <TH>Status</TH>
              <TH>Actions</TH>
            </TR>
          </THead>
          <TBody>
            {rows.map((quote) => (
              <TR key={quote.id}>
                <TD>
                  <p className="font-semibold text-ink">{quote.reference}</p>
                  <p className="text-xs text-muted">
                    {quote.crop_name ?? quote.listing?.crop_name ?? (quote.demand_id ? "Demand quote" : "Listing quote")}
                    {quote.parent_quote_id ? " · counter offer" : ""}
                  </p>
                </TD>
                <TD>{formatQuantity(quote.quantity, quote.unit)}</TD>
                <TD>{formatNaira(quote.unit_price)}</TD>
                <TD>{formatNaira(quote.total_amount)}</TD>
                <TD>{formatDate(quote.valid_until)}</TD>
                <TD><StatusBadge status={quote.status} /></TD>
                <TD>
                  <div className="flex flex-wrap gap-1.5">
                    {["sent", "countered"].includes(quote.status) ? (
                      <>
                        <Button size="sm" onClick={() => setAccepting(quote)}>
                          <Check className="size-3.5" aria-hidden="true" /> Accept
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => openCounter(quote)}>
                          <ArrowLeftRight className="size-3.5" aria-hidden="true" /> Counter
                        </Button>
                        <Button size="sm" variant="ghost" onClick={() => setRejecting(quote)}>
                          <X className="size-3.5" aria-hidden="true" /> Reject
                        </Button>
                      </>
                    ) : null}
                    <Button size="sm" variant="ghost" onClick={() => setHistoryFor(quote)}>
                      <History className="size-3.5" aria-hidden="true" /> History
                    </Button>
                  </div>
                </TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? (
        <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Quotes" />
      ) : null}

      <ConfirmDialog
        open={!!accepting}
        onClose={() => setAccepting(null)}
        onConfirm={doAccept}
        title="Accept this quote?"
        description={accepting ? `${accepting.reference}: ${formatQuantity(accepting.quantity, accepting.unit)} at ${formatNaira(accepting.unit_price)} per ${accepting.unit.replace(/_/g, " ")}.` : ""}
        confirmLabel="Accept quote"
        loading={accept.isPending}
      />

      <Modal
        open={!!rejecting}
        onClose={() => setRejecting(null)}
        title="Reject this quote"
        description={rejecting?.reference}
        size="sm"
        footer={
          <>
            <Button variant="outline" onClick={() => setRejecting(null)}>Cancel</Button>
            <Button variant="danger" onClick={doReject} loading={reject.isPending}>Reject quote</Button>
          </>
        }
      >
        <Textarea label="Reason" optional value={rejectReason} onChange={(e) => setRejectReason(e.target.value)} maxLength={300} />
      </Modal>

      <Modal
        open={!!countering}
        onClose={() => setCountering(null)}
        title="Send a counter offer"
        description={countering ? `Original: ${formatNaira(countering.unit_price)} per ${countering.unit.replace(/_/g, " ")}` : ""}
        footer={
          <>
            <Button variant="outline" onClick={() => setCountering(null)}>Cancel</Button>
            <Button onClick={doCounter} loading={counter.isPending}>Send counter</Button>
          </>
        }
      >
        <div className="space-y-3">
          <div className="grid gap-3 sm:grid-cols-2">
            <Input label="Your unit price (₦)" type="number" min={0} step="0.01" required value={counterPrice} onChange={(e) => setCounterPrice(e.target.value)} />
            <Input label="Quantity" type="number" min={0} step="0.01" optional value={counterQty} onChange={(e) => setCounterQty(e.target.value)} hint={countering ? `Original ${countering.quantity}` : undefined} />
          </div>
          <Textarea label="Note" optional value={counterNote} onChange={(e) => setCounterNote(e.target.value)} maxLength={300} />
        </div>
      </Modal>

      <Modal
        open={!!historyFor}
        onClose={() => setHistoryFor(null)}
        title="Quote history"
        description={historyFor?.reference}
        size="lg"
      >
        {history.isLoading ? (
          <SkeletonTable rows={3} cols={3} />
        ) : history.isError ? (
          <ErrorState error={history.error} onRetry={() => void history.refetch()} compact />
        ) : itemsOf(history.data).length === 0 ? (
          <EmptyState title="No history entries" description="The history endpoint returned no events for this quote." />
        ) : (
          <ol className="space-y-3">
            {itemsOf(history.data).map((event, index) => (
              <li key={index} className="rounded-lg border border-line p-3 text-sm">
                <pre className="overflow-x-auto whitespace-pre-wrap break-words text-xs text-muted">
                  {JSON.stringify(event, null, 2)}
                </pre>
              </li>
            ))}
          </ol>
        )}
        <p className="mt-2 text-xs text-muted">Last refreshed {formatDateTime(new Date())}</p>
      </Modal>
    </>
  );
}
