"use client";

import { useState } from "react";
import { BadgeCheck, X } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Modal } from "@/components/ui/modal";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useDecideVerification, useVerificationQueue } from "@/lib/hooks/admin";
import { errorMessage } from "@/lib/api/client";
import { formatDate } from "@/lib/utils";
import type { VerificationItem } from "@/lib/api/types";

export default function VerificationsPage() {
  const queue = useVerificationQueue();
  const decide = useDecideVerification();
  const { toast } = useToast();
  const [rejecting, setRejecting] = useState<{ entity: string; item: VerificationItem } | null>(null);
  const [note, setNote] = useState("");

  const groups = [
    { entity: "farmers", label: "Farmers", items: queue.data?.farmers ?? [] },
    { entity: "buyers", label: "Buyers", items: queue.data?.buyers ?? [] },
    { entity: "transporters", label: "Transporters", items: queue.data?.transporters ?? [] },
    { entity: "items", label: "Other profiles", items: queue.data?.items ?? [] },
  ];

  async function approve(entity: string, item: VerificationItem) {
    try {
      await decide.mutateAsync({ entity, id: item.id, decision: "approve" });
      toast({ title: "Verification approved", tone: "success" });
    } catch (err) {
      toast({ title: "Could not approve", description: errorMessage(err), tone: "error" });
    }
  }

  async function reject() {
    if (!rejecting) return;
    try {
      await decide.mutateAsync({ entity: rejecting.entity, id: rejecting.item.id, decision: "reject", note: note || undefined });
      toast({ title: "Verification rejected", tone: "success" });
      setRejecting(null);
      setNote("");
    } catch (err) {
      toast({ title: "Could not reject", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader title="Verifications" description="Approve or reject pending farmer, buyer and transporter profiles. The queue refreshes every 30 seconds." />

      {queue.isLoading ? (
        <div className="grid gap-4 lg:grid-cols-2">
          <Skeleton className="h-40" /><Skeleton className="h-40" />
        </div>
      ) : queue.isError ? (
        <ErrorState error={queue.error} onRetry={() => void queue.refetch()} title="Verification queue unavailable" />
      ) : groups.every((group) => group.items.length === 0) ? (
        <EmptyState title="Queue is clear" description="No profiles are waiting for verification." icon={<BadgeCheck className="size-6" aria-hidden="true" />} />
      ) : (
        <div className="grid gap-4 lg:grid-cols-2">
          {groups.filter((group) => group.items.length > 0).map((group) => (
            <Card key={group.entity}>
              <CardHeader title={group.label} description={`${group.items.length} pending`} />
              <CardContent>
                <ul className="space-y-2">
                  {group.items.map((item) => (
                    <li key={`${group.entity}-${item.id}`} className="rounded-lg border border-line px-3 py-2">
                      <div className="flex flex-wrap items-start justify-between gap-2">
                        <div>
                          <p className="text-sm font-semibold text-ink">{item.full_name ?? item.business_name ?? item.company_name ?? item.id.slice(0, 8)}</p>
                          <p className="text-xs text-muted">
                            {[item.state, item.lga].filter(Boolean).join(" · ") || "Location not recorded"}
                            {item.created_at ? ` · submitted ${formatDate(item.created_at)}` : ""}
                          </p>
                        </div>
                        <Badge tone="warning">{item.verification_status ?? "pending"}</Badge>
                      </div>
                      <div className="mt-2 flex gap-2">
                        <Button size="sm" onClick={() => approve(group.entity, item)} loading={decide.isPending}>
                          <BadgeCheck className="size-3.5" aria-hidden="true" /> Approve
                        </Button>
                        <Button size="sm" variant="outline" onClick={() => setRejecting({ entity: group.entity, item })}>
                          <X className="size-3.5" aria-hidden="true" /> Reject
                        </Button>
                      </div>
                    </li>
                  ))}
                </ul>
              </CardContent>
            </Card>
          ))}
        </div>
      )}

      <Modal
        open={!!rejecting}
        onClose={() => setRejecting(null)}
        title="Reject verification"
        description={rejecting ? (rejecting.item.full_name ?? rejecting.item.business_name ?? rejecting.item.company_name ?? rejecting.item.id) : ""}
        footer={<><Button variant="outline" onClick={() => setRejecting(null)}>Cancel</Button><Button variant="danger" onClick={reject} loading={decide.isPending}>Reject</Button></>}
      >
        <Textarea label="Reason" value={note} onChange={(e) => setNote(e.target.value)} maxLength={400} hint="Shared with the applicant by the notification service." />
      </Modal>
    </AuthGuard>
  );
}
