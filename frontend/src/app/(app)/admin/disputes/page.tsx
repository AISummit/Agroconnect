"use client";

import { useState } from "react";
import Link from "next/link";
import { Scale } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { Modal } from "@/components/ui/modal";
import { Textarea } from "@/components/ui/textarea";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useDisputes, useResolveDispute, useReviewDispute } from "@/lib/hooks/disputes";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDateTime, titleCase } from "@/lib/utils";
import type { Dispute } from "@/lib/api/types";

export default function AdminDisputesPage() {
  const [status, setStatus] = useState("open");
  const [page, setPage] = useState(1);
  const disputes = useDisputes({ status: status || undefined, page, per_page: 20 });
  const review = useReviewDispute();
  const resolve = useResolveDispute();
  const { toast } = useToast();
  const [resolving, setResolving] = useState<Dispute | null>(null);
  const [resolution, setResolution] = useState("");
  const [outcome, setOutcome] = useState("resolved");

  const rows = itemsOf(disputes.data);
  const metaPage = metaOf(disputes.data);

  async function markUnderReview(dispute: Dispute) {
    try {
      await review.mutateAsync({ id: dispute.id });
      toast({ title: "Dispute moved to review", tone: "success" });
    } catch (err) {
      toast({ title: "Could not update the dispute", description: errorMessage(err), tone: "error" });
    }
  }

  async function submitResolution() {
    if (!resolving) return;
    if (!resolution.trim()) {
      toast({ title: "Write the resolution the parties will see", tone: "error" });
      return;
    }
    try {
      await resolve.mutateAsync({ id: resolving.id, resolution: resolution.trim(), status: outcome });
      toast({ title: "Dispute resolved", tone: "success" });
      setResolving(null);
      setResolution("");
    } catch (err) {
      toast({ title: "Could not resolve the dispute", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader title="Disputes" description="Review order disputes and record a resolution. Resolutions are visible to both parties." />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} placeholder="All statuses" options={["open", "under_review", "resolved", "rejected"].map((s) => ({ value: s, label: titleCase(s) }))} />
          <div className="flex items-end"><Button variant="outline" fullWidth onClick={() => { setStatus(""); setPage(1); }}>Show all</Button></div>
        </CardContent>
      </Card>

      {disputes.isLoading ? (
        <SkeletonTable rows={6} cols={4} />
      ) : disputes.isError ? (
        <ErrorState error={disputes.error} onRetry={() => void disputes.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No disputes" description="No disputes match this status filter." icon={<Scale className="size-6" aria-hidden="true" />} />
      ) : (
        <TableWrap label="Disputes">
          <THead><TR><TH>Order</TH><TH>Reason</TH><TH>Status</TH><TH>Raised</TH><TH>Actions</TH></TR></THead>
          <TBody>
            {rows.map((dispute) => (
              <TR key={dispute.id}>
                <TD>
                  <Link href={`/orders/${dispute.order_id}`} className="font-semibold text-primary hover:underline">{dispute.order_number ?? dispute.order_id.slice(0, 8)}</Link>
                  <p className="text-xs text-muted">{dispute.raised_by_name ?? "Raised by a platform user"}</p>
                </TD>
                <TD>
                  <p className="font-medium text-ink">{titleCase(dispute.reason)}</p>
                  <p className="max-w-64 truncate text-xs text-muted">{dispute.description ?? "No description"}</p>
                </TD>
                <TD><Badge tone={dispute.status === "resolved" ? "success" : dispute.status === "open" ? "warning" : "info"}>{titleCase(dispute.status)}</Badge></TD>
                <TD>{formatDateTime(dispute.created_at)}</TD>
                <TD>
                  <div className="flex flex-wrap gap-1.5">
                    {dispute.status === "open" ? <Button size="sm" variant="outline" onClick={() => markUnderReview(dispute)} loading={review.isPending}>Start review</Button> : null}
                    <Button size="sm" onClick={() => { setResolving(dispute); setResolution(""); setOutcome("resolved"); }}>Resolve</Button>
                  </div>
                </TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Disputes" /> : null}

      <Modal
        open={!!resolving}
        onClose={() => setResolving(null)}
        title="Resolve dispute"
        description={resolving ? `Order ${resolving.order_number ?? resolving.order_id.slice(0, 8)} · ${titleCase(resolving.reason)}` : ""}
        footer={<><Button variant="outline" onClick={() => setResolving(null)}>Cancel</Button><Button onClick={submitResolution} loading={resolve.isPending}>Record resolution</Button></>}
      >
        <div className="space-y-3">
          <Select label="Outcome" value={outcome} onChange={(e) => setOutcome(e.target.value)} options={[{ value: "resolved", label: "Resolved" }, { value: "rejected", label: "Rejected" }, { value: "under_review", label: "Keep under review" }]} />
          <Textarea label="Resolution" required value={resolution} onChange={(e) => setResolution(e.target.value)} maxLength={600} hint="State the decision and any refund or replacement agreed." />
        </div>
      </Modal>
    </AuthGuard>
  );
}
