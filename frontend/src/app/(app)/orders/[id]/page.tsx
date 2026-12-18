"use client";

import { useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { AlertTriangle, ArrowLeft, Ban, CheckCircle2, CreditCard, FileText, Play, Receipt } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { EscrowCard } from "@/components/domain/escrow-card";
import { OrderTimeline } from "@/components/domain/order-timeline";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Modal, ConfirmDialog } from "@/components/ui/modal";
import { Textarea } from "@/components/ui/textarea";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { Tabs } from "@/components/ui/tabs";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useAdvanceOrder, useApproveOrder, useCancelOrder, useOrder, useOrderInvoice, useOrderReceipt, useOrderTimeline, useSubmitOrder } from "@/lib/hooks/orders";
import { useDemoPay, useInitiatePayment, useOrderPayments, useVerifyPayment } from "@/lib/hooks/payments";
import { useRaiseDispute } from "@/lib/hooks/disputes";
import { useAuth } from "@/lib/auth/auth-context";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { ORDER_TRANSITIONS } from "@/lib/constants";
import { formatDate, formatDateTime, formatNaira, formatQuantity, titleCase } from "@/lib/utils";

export default function OrderDetailPage() {
  const params = useParams<{ id: string }>();
  const id = params?.id;
  const order = useOrder(id);
  const timeline = useOrderTimeline(id);
  const invoice = useOrderInvoice(id);
  const receipt = useOrderReceipt(id);
  const payments = useOrderPayments(id);
  const submit = useSubmitOrder();
  const approve = useApproveOrder();
  const advance = useAdvanceOrder();
  const cancel = useCancelOrder();
  const initiate = useInitiatePayment();
  const verify = useVerifyPayment();
  const demoPay = useDemoPay();
  const dispute = useRaiseDispute();
  const { hasPermission } = useAuth();
  const { toast } = useToast();

  const [confirmCancel, setConfirmCancel] = useState(false);
  const [cancelReason, setCancelReason] = useState("");
  const [disputeOpen, setDisputeOpen] = useState(false);
  const [disputeReason, setDisputeReason] = useState("quality");
  const [disputeText, setDisputeText] = useState("");

  if (order.isLoading) {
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

  if (order.isError || !order.data) {
    return (
      <>
        <PageHeader title="Order" breadcrumbs={[{ href: "/orders", label: "Orders" }, { label: "Order" }]} />
        <ErrorState error={order.error} onRetry={() => void order.refetch()} title="Could not load this order" />
      </>
    );
  }

  const data = order.data;
  const transitions = data.allowed_transitions ?? ORDER_TRANSITIONS[data.status] ?? [];
  const paymentRows = itemsOf(payments.data);
  const latestPayment = paymentRows[0];

  async function act(run: () => Promise<unknown>, message: string) {
    try {
      await run();
      toast({ title: message, tone: "success" });
    } catch (err) {
      toast({ title: "Order action failed", description: errorMessage(err), tone: "error" });
    }
  }

  async function pay() {
    try {
      const payment = await initiate.mutateAsync({ order_id: data.id });
      toast({
        title: payment.status === "paid" ? "Payment already settled" : "Payment initiated",
        description: payment.authorization_url ? "Complete it at the provider URL, or use the demo pay button." : "Provider returned no checkout URL.",
        tone: "success",
      });
      if (payment.authorization_url) window.open(payment.authorization_url, "_blank", "noopener,noreferrer");
    } catch (err) {
      toast({ title: "Could not initiate payment", description: errorMessage(err), tone: "error" });
    }
  }

  async function runDemoPay(reference: string) {
    try {
      await demoPay.mutateAsync(reference);
      toast({ title: "Demo payment recorded", description: "The provider callback path was used.", tone: "success" });
    } catch (err) {
      toast({ title: "Demo payment failed", description: errorMessage(err), tone: "error" });
    }
  }

  async function raiseDispute() {
    try {
      await dispute.mutateAsync({ order_id: data.id, reason: disputeReason, description: disputeText || undefined });
      setDisputeOpen(false);
      setDisputeText("");
      toast({ title: "Dispute raised", tone: "success" });
    } catch (err) {
      toast({ title: "Could not raise the dispute", description: errorMessage(err), tone: "error" });
    }
  }

  const invoicePanel = invoice.isLoading ? (
    <Skeleton className="h-56 w-full" />
  ) : invoice.isError ? (
    <ErrorState error={invoice.error} onRetry={() => void invoice.refetch()} compact title="Invoice unavailable" />
  ) : invoice.data ? (
    <div className="space-y-3">
      <dl className="grid grid-cols-2 gap-2 text-sm">
        <div><dt className="text-xs text-muted">Invoice</dt><dd className="font-semibold">{invoice.data.reference ?? invoice.data.order_number ?? data.order_number}</dd></div>
        <div><dt className="text-xs text-muted">Issued</dt><dd className="font-semibold">{formatDateTime(invoice.data.issued_at)}</dd></div>
        <div><dt className="text-xs text-muted">Subtotal</dt><dd className="font-semibold">{formatNaira(invoice.data.subtotal ?? data.subtotal)}</dd></div>
        <div><dt className="text-xs text-muted">Logistics</dt><dd className="font-semibold">{formatNaira(invoice.data.logistics_fee ?? data.logistics_fee)}</dd></div>
        <div><dt className="text-xs text-muted">Platform fee</dt><dd className="font-semibold">{formatNaira(invoice.data.platform_fee ?? data.platform_fee)}</dd></div>
        <div><dt className="text-xs text-muted">Total</dt><dd className="font-semibold">{formatNaira(invoice.data.total_amount ?? data.total_amount)}</dd></div>
      </dl>
      {(invoice.data.items ?? []).length > 0 ? (
        <TableWrap label="Invoice lines">
          <THead><TR><TH>Item</TH><TH>Quantity</TH><TH>Unit price</TH><TH>Line total</TH></TR></THead>
          <TBody>
            {(invoice.data.items ?? []).map((item, index) => (
              <TR key={`${item.crop_name}-${index}`}>
                <TD>{item.crop_name}</TD>
                <TD>{formatQuantity(item.quantity, item.unit)}</TD>
                <TD>{formatNaira(item.unit_price)}</TD>
                <TD>{formatNaira(item.line_total)}</TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      ) : null}
    </div>
  ) : (
    <EmptyState title="No invoice returned" description="The invoice endpoint returned an empty body." />
  );

  const receiptPanel = receipt.isLoading ? (
    <Skeleton className="h-40 w-full" />
  ) : receipt.isError ? (
    <ErrorState error={receipt.error} onRetry={() => void receipt.refetch()} compact title="Receipt unavailable" />
  ) : receipt.data ? (
    <dl className="grid grid-cols-2 gap-2 text-sm">
      <div><dt className="text-xs text-muted">Receipt</dt><dd className="font-semibold">{receipt.data.reference ?? receipt.data.order_number ?? data.order_number}</dd></div>
      <div><dt className="text-xs text-muted">Payment status</dt><dd className="font-semibold">{titleCase(receipt.data.payment_status ?? data.payment_status)}</dd></div>
      <div><dt className="text-xs text-muted">Total paid</dt><dd className="font-semibold">{formatNaira(receipt.data.total_amount ?? data.total_amount)}</dd></div>
      <div><dt className="text-xs text-muted">Paid at</dt><dd className="font-semibold">{formatDateTime(data.paid_at)}</dd></div>
    </dl>
  ) : (
    <EmptyState title="No receipt yet" description="A receipt becomes available after payment is verified." />
  );

  return (
    <>
      <PageHeader
        title={data.order_number}
        description={`${data.crop_name} · ${formatQuantity(data.quantity, data.unit)} · created ${formatDate(data.created_at)}`}
        breadcrumbs={[{ href: "/orders", label: "Orders" }, { label: data.order_number }]}
        actions={
          <>
            <Link href="/orders" className="inline-flex min-h-11 items-center gap-1 rounded-lg border-2 border-line px-3 font-semibold text-ink hover:border-primary">
              <ArrowLeft className="size-4" aria-hidden="true" /> Back
            </Link>
            {data.status === "draft" && hasPermission("order:update") ? (
              <Button onClick={() => act(() => submit.mutateAsync(data.id), "Order submitted")} loading={submit.isPending}>
                <Play className="size-4" aria-hidden="true" /> Submit
              </Button>
            ) : null}
            {data.status === "awaiting_approval" && hasPermission("order:update") ? (
              <Button onClick={() => act(() => approve.mutateAsync(data.id), "Order approved")} loading={approve.isPending}>
                <CheckCircle2 className="size-4" aria-hidden="true" /> Approve
              </Button>
            ) : null}
            {hasPermission("payment:initiate") && data.payment_status !== "paid" ? (
              <Button variant="outline" onClick={pay} loading={initiate.isPending}>
                <CreditCard className="size-4" aria-hidden="true" /> Pay now
              </Button>
            ) : null}
            {hasPermission("order:cancel") && !["cancelled", "completed", "refunded"].includes(data.status) ? (
              <Button variant="danger" onClick={() => setConfirmCancel(true)}>
                <Ban className="size-4" aria-hidden="true" /> Cancel
              </Button>
            ) : null}
          </>
        }
      />

      <div className="grid gap-4 lg:grid-cols-3">
        <div className="space-y-4 lg:col-span-2">
          <EscrowCard orderId={data.id} />

          <Card>
            <CardHeader title="Order summary" actions={<StatusBadge status={data.status} />} />
            <CardContent>
              <dl className="grid grid-cols-2 gap-4 sm:grid-cols-4">
                <div><dt className="text-xs uppercase tracking-wide text-muted">Crop</dt><dd className="font-semibold">{data.crop_name}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Quantity</dt><dd className="font-semibold">{formatQuantity(data.quantity, data.unit)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Unit price</dt><dd className="font-semibold">{formatNaira(data.unit_price)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Total</dt><dd className="font-semibold">{formatNaira(data.total_amount)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Subtotal</dt><dd className="font-semibold">{formatNaira(data.subtotal)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Logistics</dt><dd className="font-semibold">{formatNaira(data.logistics_fee)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Platform fee</dt><dd className="font-semibold">{formatNaira(data.platform_fee)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Payment</dt><dd><Badge tone={data.payment_status === "paid" ? "success" : "neutral"}>{titleCase(data.payment_status)}</Badge></dd></div>
                <div className="col-span-2"><dt className="text-xs uppercase tracking-wide text-muted">Delivery address</dt><dd className="font-semibold">{data.delivery_address ?? "—"}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Required by</dt><dd className="font-semibold">{formatDate(data.required_by)}</dd></div>
                <div><dt className="text-xs uppercase tracking-wide text-muted">Buyer</dt><dd className="font-semibold">{data.buyer?.full_name ?? data.buyer_id.slice(0, 8)}</dd></div>
              </dl>
              {data.is_demo ? <Badge tone="outline" className="mt-3 border-dashed">Demo data</Badge> : null}
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Documents" description="Server-generated invoice and receipt JSON." />
            <CardContent>
              <Tabs
                label="Order documents"
                items={[
                  { id: "invoice", label: "Invoice", content: invoicePanel },
                  { id: "receipt", label: "Receipt", content: receiptPanel },
                ]}
              />
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Payments" description="Provider callbacks are verified server-side." actions={<Button size="sm" variant="outline" onClick={pay} loading={initiate.isPending}><Receipt className="size-4" aria-hidden="true" /> New payment</Button>} />
            <CardContent>
              {payments.isLoading ? (
                <Skeleton className="h-24 w-full" />
              ) : payments.isError ? (
                <ErrorState error={payments.error} onRetry={() => void payments.refetch()} compact />
              ) : paymentRows.length === 0 ? (
                <EmptyState title="No payments" description="Initiate a payment to create the provider reference." />
              ) : (
                <TableWrap label="Payments">
                  <THead><TR><TH>Reference</TH><TH>Amount</TH><TH>Status</TH><TH>Provider</TH><TH>Actions</TH></TR></THead>
                  <TBody>
                    {paymentRows.map((payment) => (
                      <TR key={payment.id}>
                        <TD><span className="font-mono text-xs">{payment.reference}</span></TD>
                        <TD>{formatNaira(payment.amount)}</TD>
                        <TD><Badge tone={payment.status === "paid" ? "success" : payment.status === "failed" ? "danger" : "warning"}>{titleCase(payment.status)}</Badge></TD>
                        <TD>{payment.provider}</TD>
                        <TD>
                          <div className="flex flex-wrap gap-1.5">
                            {payment.status !== "paid" ? (
                              <Button size="sm" variant="outline" loading={verify.isPending} onClick={() => act(() => verify.mutateAsync({ reference: payment.reference }), "Payment verified")}>Verify</Button>
                            ) : null}
                            {payment.provider === "demo" && payment.status !== "paid" ? (
                              <Button size="sm" onClick={() => runDemoPay(payment.reference)} loading={demoPay.isPending}>Demo pay</Button>
                            ) : null}
                          </div>
                        </TD>
                      </TR>
                    ))}
                  </TBody>
                </TableWrap>
              )}
            </CardContent>
          </Card>
        </div>

        <div className="space-y-4">
          <Card>
            <CardHeader title="Advance order" description="Legal transitions only." />
            <CardContent>
              {transitions.length === 0 ? (
                <p className="text-sm text-muted">This order is in a terminal state.</p>
              ) : (
                <div className="flex flex-wrap gap-2">
                  {transitions
                    .filter((next) => next !== "cancelled")
                    .map((next) => (
                      <Button
                        key={next}
                        size="sm"
                        variant={next === "disputed" ? "danger" : "outline"}
                        loading={advance.isPending}
                        disabled={!hasPermission("order:update")}
                        onClick={() => act(() => advance.mutateAsync({ id: data.id, status: next }), `Order moved to ${titleCase(next)}`)}
                      >
                        {titleCase(next)}
                      </Button>
                    ))}
                </div>
              )}
              {!hasPermission("order:update") ? <p className="mt-2 text-xs text-muted">Your role cannot advance this order.</p> : null}
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Timeline" description="Audit-linked order events." />
            <CardContent>
              {timeline.isLoading ? (
                <Skeleton className="h-32 w-full" />
              ) : timeline.isError ? (
                <ErrorState error={timeline.error} onRetry={() => void timeline.refetch()} compact title="Timeline unavailable" />
              ) : (
                <OrderTimeline events={itemsOf(timeline.data)} />
              )}
            </CardContent>
          </Card>

          <Card>
            <CardHeader title="Dispute" description="Raise a dispute while the order is active." />
            <CardContent>
              <Button variant="outline" fullWidth onClick={() => setDisputeOpen(true)}>
                <AlertTriangle className="size-4" aria-hidden="true" /> Raise dispute
              </Button>
              <p className="mt-2 text-xs text-muted">
                Disputes freeze the order for review. Include what you observed and any evidence references.
              </p>
            </CardContent>
          </Card>

          {latestPayment?.authorization_url ? (
            <Card>
              <CardHeader title="Last payment" />
              <CardContent>
                <p className="text-sm text-muted">Reference <span className="font-mono text-xs">{latestPayment.reference}</span></p>
                <p className="mt-1 text-sm">Status: <strong>{titleCase(latestPayment.status)}</strong></p>
                <a href={latestPayment.authorization_url} target="_blank" rel="noopener noreferrer" className="mt-2 inline-flex items-center gap-1 text-sm font-semibold text-primary underline">
                  <FileText className="size-4" aria-hidden="true" /> Open payment page
                </a>
              </CardContent>
            </Card>
          ) : null}
        </div>
      </div>

      <ConfirmDialog
        open={confirmCancel}
        onClose={() => setConfirmCancel(false)}
        onConfirm={async () => {
          await act(() => cancel.mutateAsync({ id: data.id, reason: cancelReason.trim() || undefined }), "Order cancelled");
          setConfirmCancel(false);
          setCancelReason("");
        }}
        title="Cancel this order?"
        description={cancelReason || "Stock reservations are released. This cannot be undone."}
        confirmLabel="Cancel order"
        destructive
        loading={cancel.isPending}
      >
        <Textarea
          label="Reason"
          optional
          rows={2}
          maxLength={280}
          value={cancelReason}
          onChange={(event) => setCancelReason(event.target.value)}
          placeholder="Why is this order being cancelled? The buyer and farmer both see this."
        />
      </ConfirmDialog>

      <Modal
        open={disputeOpen}
        onClose={() => setDisputeOpen(false)}
        title="Raise a dispute"
        description={`Order ${data.order_number}`}
        footer={
          <>
            <Button variant="outline" onClick={() => setDisputeOpen(false)}>Cancel</Button>
            <Button variant="danger" onClick={raiseDispute} loading={dispute.isPending}>Raise dispute</Button>
          </>
        }
      >
        <div className="space-y-3">
          <Select
            label="Reason"
            value={disputeReason}
            onChange={(e) => setDisputeReason(e.target.value)}
            options={[
              { value: "quality", label: "Quality does not match grade" },
              { value: "quantity", label: "Short quantity" },
              { value: "delivery", label: "Delivery problem" },
              { value: "payment", label: "Payment problem" },
              { value: "other", label: "Other" },
            ]}
          />
          <Textarea label="What happened?" value={disputeText} onChange={(e) => setDisputeText(e.target.value)} maxLength={600} hint="Facts help the support officer resolve this faster." />
        </div>
      </Modal>
    </>
  );
}
