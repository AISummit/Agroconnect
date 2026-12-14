"use client";

import { useState } from "react";
import { LifeBuoy, Plus } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { Input } from "@/components/ui/input";
import { Textarea } from "@/components/ui/textarea";
import { Modal } from "@/components/ui/modal";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useCreateSupportTicket, useSupportTickets, useUpdateSupportTicket } from "@/lib/hooks/admin";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { formatDateTime, titleCase } from "@/lib/utils";
import type { SupportTicket } from "@/lib/api/types";

export default function SupportTicketsPage() {
  const [status, setStatus] = useState("open");
  const [page, setPage] = useState(1);
  const tickets = useSupportTickets({ status: status || undefined, page, per_page: 20 });
  const createTicket = useCreateSupportTicket();
  const updateTicket = useUpdateSupportTicket();
  const { toast } = useToast();
  const [creating, setCreating] = useState(false);
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [priority, setPriority] = useState("normal");
  const [resolving, setResolving] = useState<SupportTicket | null>(null);
  const [resolution, setResolution] = useState("");

  const rows = itemsOf(tickets.data);
  const metaPage = metaOf(tickets.data);

  async function create() {
    if (!subject.trim() || !body.trim()) {
      toast({ title: "Subject and body are required", tone: "error" });
      return;
    }
    try {
      await createTicket.mutateAsync({ subject: subject.trim(), body: body.trim(), priority });
      toast({ title: "Ticket created", tone: "success" });
      setCreating(false);
      setSubject("");
      setBody("");
    } catch (err) {
      toast({ title: "Could not create the ticket", description: errorMessage(err), tone: "error" });
    }
  }

  async function resolve() {
    if (!resolving) return;
    try {
      await updateTicket.mutateAsync({ id: resolving.id, status: "resolved", resolution: resolution || undefined });
      toast({ title: "Ticket resolved", tone: "success" });
      setResolving(null);
      setResolution("");
    } catch (err) {
      toast({ title: "Could not resolve the ticket", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader
        title="Support tickets"
        description="Ticket triage with priority and resolution. The same endpoint serves phone, WhatsApp and web tickets."
        actions={<Button onClick={() => setCreating(true)}><Plus className="size-4" aria-hidden="true" /> New ticket</Button>}
      />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} placeholder="All statuses" options={["open", "in_progress", "resolved", "closed"].map((s) => ({ value: s, label: titleCase(s) }))} />
          <div className="flex items-end"><Button variant="outline" fullWidth onClick={() => { setStatus(""); setPage(1); }}>Show all</Button></div>
        </CardContent>
      </Card>

      {tickets.isLoading ? (
        <SkeletonTable rows={6} cols={4} />
      ) : tickets.isError ? (
        <ErrorState error={tickets.error} onRetry={() => void tickets.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No tickets" description="No support tickets match this filter." icon={<LifeBuoy className="size-6" aria-hidden="true" />} />
      ) : (
        <TableWrap label="Support tickets">
          <THead><TR><TH>Subject</TH><TH>Category</TH><TH>Priority</TH><TH>Status</TH><TH>Created</TH><TH>Actions</TH></TR></THead>
          <TBody>
            {rows.map((ticket) => (
              <TR key={ticket.id}>
                <TD>
                  <p className="font-semibold text-ink">{ticket.subject}</p>
                  <p className="max-w-72 truncate text-xs text-muted">{ticket.body}</p>
                </TD>
                <TD>{titleCase(ticket.category)}</TD>
                <TD><Badge tone={ticket.priority === "high" || ticket.priority === "urgent" ? "danger" : "neutral"}>{titleCase(ticket.priority)}</Badge></TD>
                <TD><Badge tone={ticket.status === "resolved" ? "success" : "warning"}>{titleCase(ticket.status)}</Badge></TD>
                <TD className="text-xs text-muted">{formatDateTime(ticket.created_at)}</TD>
                <TD>
                  <Button size="sm" variant="outline" onClick={() => { setResolving(ticket); setResolution(ticket.resolution ?? ""); }}>Resolve</Button>
                </TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Tickets" /> : null}

      <Modal
        open={creating}
        onClose={() => setCreating(false)}
        title="New support ticket"
        description="Logged against your account. Use it for anything the queues do not cover."
        footer={<><Button variant="outline" onClick={() => setCreating(false)}>Cancel</Button><Button onClick={create} loading={createTicket.isPending}>Create ticket</Button></>}
      >
        <div className="space-y-3">
          <Input label="Subject" required value={subject} onChange={(e) => setSubject(e.target.value)} />
          <Textarea label="Details" required value={body} onChange={(e) => setBody(e.target.value)} maxLength={1000} />
          <Select label="Priority" value={priority} onChange={(e) => setPriority(e.target.value)} options={["low", "normal", "high", "urgent"].map((p) => ({ value: p, label: titleCase(p) }))} />
        </div>
      </Modal>

      <Modal
        open={!!resolving}
        onClose={() => setResolving(null)}
        title="Resolve ticket"
        description={resolving?.subject}
        footer={<><Button variant="outline" onClick={() => setResolving(null)}>Cancel</Button><Button onClick={resolve} loading={updateTicket.isPending}>Mark resolved</Button></>}
      >
        <Textarea label="Resolution" value={resolution} onChange={(e) => setResolution(e.target.value)} maxLength={600} hint="Shared with the requester." />
      </Modal>
    </AuthGuard>
  );
}
