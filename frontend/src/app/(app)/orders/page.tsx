"use client";

import { useState } from "react";
import Link from "next/link";
import { ArrowRight, Package } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/select";
import { Card, CardContent } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useOrders } from "@/lib/hooks/orders";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { ORDER_STATUS_TONES } from "@/lib/constants";
import { formatDate, formatNaira, formatQuantity, titleCase } from "@/lib/utils";

const STATUS_OPTIONS = Object.keys(ORDER_STATUS_TONES).map((status) => ({ value: status, label: titleCase(status) }));

export default function OrdersPage() {
  const [status, setStatus] = useState("");
  const [payment, setPayment] = useState("");
  const [page, setPage] = useState(1);
  const orders = useOrders({ status: status || undefined, payment_status: payment || undefined, page, per_page: 15 });
  const rows = itemsOf(orders.data);
  const metaPage = metaOf(orders.data);

  return (
    <>
      <PageHeader
        title="Orders"
        description="Every order you can see. The API scopes the list by your role and ownership."
        actions={<Link href="/marketplace" className="inline-flex min-h-11 items-center rounded-lg border-2 border-primary/30 px-4 font-semibold text-primary hover:border-primary">Find supply</Link>}
      />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} placeholder="All statuses" options={STATUS_OPTIONS} />
          <Select
            label="Payment"
            value={payment}
            onChange={(e) => { setPayment(e.target.value); setPage(1); }}
            placeholder="Any payment state"
            options={[
              { value: "unpaid", label: "Unpaid" },
              { value: "initiated", label: "Initiated" },
              { value: "paid", label: "Paid" },
              { value: "failed", label: "Failed" },
              { value: "refunded", label: "Refunded" },
            ]}
          />
          <div className="flex items-end">
            <Button variant="outline" fullWidth onClick={() => { setStatus(""); setPayment(""); setPage(1); }}>
              Clear filters
            </Button>
          </div>
        </CardContent>
      </Card>

      <div aria-live="polite" className="mb-2 text-sm text-muted">
        {orders.isFetching && !orders.isLoading ? "Refreshing…" : metaPage ? `${metaPage.total} order${metaPage.total === 1 ? "" : "s"}` : ""}
      </div>

      {orders.isLoading ? (
        <SkeletonTable rows={6} cols={6} />
      ) : orders.isError ? (
        <ErrorState error={orders.error} onRetry={() => void orders.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No orders"
          description="Orders appear once a quote is accepted or a listing is reserved. Filters may also be hiding them."
          icon={<Package className="size-6" aria-hidden="true" />}
          action={<Link href="/marketplace" className="inline-flex min-h-11 items-center rounded-lg bg-primary px-4 font-semibold text-primary-ink">Browse the marketplace</Link>}
        />
      ) : (
        <TableWrap label="Orders">
          <THead>
            <TR>
              <TH>Order</TH>
              <TH>Crop</TH>
              <TH>Quantity</TH>
              <TH>Total</TH>
              <TH>Status</TH>
              <TH>Payment</TH>
              <TH>Required by</TH>
              <TH><span className="sr-only">Open</span></TH>
            </TR>
          </THead>
          <TBody>
            {rows.map((order) => (
              <TR key={order.id}>
                <TD>
                  <p className="font-semibold text-ink">{order.order_number}</p>
                  <p className="text-xs text-muted">{formatDate(order.created_at)}</p>
                </TD>
                <TD>{order.crop_name}</TD>
                <TD>{formatQuantity(order.quantity, order.unit)}</TD>
                <TD>{formatNaira(order.total_amount)}</TD>
                <TD><StatusBadge status={order.status} /></TD>
                <TD><Badge tone={order.payment_status === "paid" ? "success" : order.payment_status === "failed" ? "danger" : "neutral"}>{titleCase(order.payment_status)}</Badge></TD>
                <TD>{formatDate(order.required_by)}</TD>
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

      {metaPage ? (
        <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Orders" />
      ) : null}
    </>
  );
}
