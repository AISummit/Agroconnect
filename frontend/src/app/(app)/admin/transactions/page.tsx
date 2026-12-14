"use client";

import { useState } from "react";
import { CreditCard } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useAdminTransactions } from "@/lib/hooks/admin";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { formatDateTime, formatNaira, titleCase } from "@/lib/utils";

export default function TransactionsPage() {
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const transactions = useAdminTransactions({ status: status || undefined, page, per_page: 20 });
  const rows = itemsOf(transactions.data);
  const metaPage = metaOf(transactions.data);

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader title="Transactions" description="Payments recorded against orders, with provider references." />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} placeholder="All statuses" options={["initiated", "pending", "paid", "failed", "refunded"].map((s) => ({ value: s, label: titleCase(s) }))} />
          <div className="flex items-end"><Button variant="outline" fullWidth onClick={() => { setStatus(""); setPage(1); }}>Clear</Button></div>
        </CardContent>
      </Card>

      {transactions.isLoading ? (
        <SkeletonTable rows={8} cols={5} />
      ) : transactions.isError ? (
        <ErrorState error={transactions.error} onRetry={() => void transactions.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No transactions" description="No payments match this filter." icon={<CreditCard className="size-6" aria-hidden="true" />} />
      ) : (
        <TableWrap label="Transactions">
          <THead><TR><TH>Reference</TH><TH>Order</TH><TH>Amount</TH><TH>Status</TH><TH>Provider</TH><TH>Paid</TH></TR></THead>
          <TBody>
            {rows.map((txn) => (
              <TR key={txn.id}>
                <TD><span className="font-mono text-xs">{txn.reference ?? txn.id.slice(0, 8)}</span></TD>
                <TD>{txn.order_number ?? txn.order_id?.slice(0, 8) ?? "—"}</TD>
                <TD>{formatNaira(txn.amount)}</TD>
                <TD><Badge tone={txn.status === "paid" ? "success" : txn.status === "failed" ? "danger" : "warning"}>{titleCase(txn.status)}</Badge></TD>
                <TD>{txn.provider ?? "—"}</TD>
                <TD>{formatDateTime(txn.paid_at ?? txn.created_at)}</TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Transactions" /> : null}
    </AuthGuard>
  );
}
