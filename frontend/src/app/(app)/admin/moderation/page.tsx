"use client";

import { useState } from "react";
import Link from "next/link";
import { Check, Eye, X } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge, StatusBadge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Modal } from "@/components/ui/modal";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useAdminListings, useAdminModerateListing } from "@/lib/hooks/admin";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatNaira, formatQuantity, relativeTime } from "@/lib/utils";
import type { Listing } from "@/lib/api/types";

export default function ModerationPage() {
  const [status, setStatus] = useState("pending_review");
  const [page, setPage] = useState(1);
  const listings = useAdminListings({ status: status || undefined, page, per_page: 20 });
  const moderate = useAdminModerateListing();
  const { toast } = useToast();
  const [rejecting, setRejecting] = useState<Listing | null>(null);
  const [note, setNote] = useState("");

  const rows = itemsOf(listings.data);
  const metaPage = metaOf(listings.data);

  async function approve(listing: Listing) {
    try {
      await moderate.mutateAsync({ id: listing.id, decision: "approve" });
      toast({ title: "Listing approved", tone: "success" });
    } catch (err) {
      toast({ title: "Could not approve", description: errorMessage(err), tone: "error" });
    }
  }

  async function reject() {
    if (!rejecting) return;
    try {
      await moderate.mutateAsync({ id: rejecting.id, decision: "reject", note: note || undefined });
      toast({ title: "Listing rejected", tone: "success" });
      setRejecting(null);
      setNote("");
    } catch (err) {
      toast({ title: "Could not reject", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader title="Moderation" description="Approve or reject listings. Risk flags and duplicate detection are reported by the API." />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} placeholder="All statuses" options={[
            { value: "pending_review", label: "Pending review" },
            { value: "active", label: "Active" },
            { value: "rejected", label: "Rejected" },
            { value: "expired", label: "Expired" },
          ]} />
          <div className="flex items-end"><Button variant="outline" fullWidth onClick={() => { setStatus(""); setPage(1); }}>Show all</Button></div>
        </CardContent>
      </Card>

      {listings.isLoading ? (
        <SkeletonTable rows={8} cols={5} />
      ) : listings.isError ? (
        <ErrorState error={listings.error} onRetry={() => void listings.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="Nothing to moderate" description="No listings match this status filter." icon={<Eye className="size-6" aria-hidden="true" />} />
      ) : (
        <TableWrap label="Moderation queue">
          <THead><TR><TH>Listing</TH><TH>Volume</TH><TH>Price</TH><TH>Risk flags</TH><TH>Status</TH><TH>Actions</TH></TR></THead>
          <TBody>
            {rows.map((listing) => (
              <TR key={listing.id}>
                <TD>
                  <Link href={`/marketplace/${listing.id}`} className="font-semibold text-primary hover:underline">{listing.crop_name}</Link>
                  <p className="text-xs text-muted">{listing.reference} · {listing.state ?? "—"} · {relativeTime(listing.created_at)}</p>
                </TD>
                <TD>{formatQuantity(listing.quantity, listing.unit)}</TD>
                <TD>{formatNaira(listing.unit_price)}</TD>
                <TD>
                  {(listing.risk_flags ?? []).length === 0 ? <span className="text-xs text-muted">None reported</span> : (
                    <div className="flex flex-wrap gap-1">{(listing.risk_flags ?? []).map((flag) => <Badge key={flag} tone="warning">{flag}</Badge>)}</div>
                  )}
                </TD>
                <TD><StatusBadge status={listing.status} /></TD>
                <TD>
                  <div className="flex flex-wrap gap-1.5">
                    <Button size="sm" onClick={() => approve(listing)} loading={moderate.isPending}><Check className="size-3.5" aria-hidden="true" /> Approve</Button>
                    <Button size="sm" variant="outline" onClick={() => setRejecting(listing)}><X className="size-3.5" aria-hidden="true" /> Reject</Button>
                  </div>
                </TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Listings" /> : null}

      <Modal
        open={!!rejecting}
        onClose={() => setRejecting(null)}
        title="Reject listing"
        description={rejecting ? `${rejecting.crop_name} · ${rejecting.reference}` : ""}
        footer={<><Button variant="outline" onClick={() => setRejecting(null)}>Cancel</Button><Button variant="danger" onClick={reject} loading={moderate.isPending}>Reject listing</Button></>}
      >
        <div className="space-y-3">
          <Input label="Moderation note" value={note} onChange={(e) => setNote(e.target.value)} optional hint="Sent to the farmer with the rejection." />
        </div>
      </Modal>
    </AuthGuard>
  );
}
