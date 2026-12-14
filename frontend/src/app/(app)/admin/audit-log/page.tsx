"use client";

import { useState } from "react";
import { ScrollText, Search } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useAuditLogs } from "@/lib/hooks/admin";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { useDebouncedValue } from "@/lib/hooks/helpers";
import { formatDateTime } from "@/lib/utils";

export default function AuditLogPage() {
  const [q, setQ] = useState("");
  const [page, setPage] = useState(1);
  const search = useDebouncedValue(q);
  const logs = useAuditLogs({ search: search || undefined, page, per_page: 25 });
  const rows = itemsOf(logs.data);
  const metaPage = metaOf(logs.data);

  return (
    <AuthGuard permission="admin:audit">
      <PageHeader title="Audit log" description="Every recorded action, with actor, entity and request reference." />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-3">
          <Input label="Search" placeholder="Action, entity or actor" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} icon={<Search className="size-4" />} />
          <div className="flex items-end"><Button variant="outline" fullWidth onClick={() => { setQ(""); setPage(1); }}>Clear</Button></div>
        </CardContent>
      </Card>

      {logs.isLoading ? (
        <SkeletonTable rows={10} cols={5} />
      ) : logs.isError ? (
        <ErrorState error={logs.error} onRetry={() => void logs.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No audit entries" description="No entries match this search." icon={<ScrollText className="size-6" aria-hidden="true" />} />
      ) : (
        <TableWrap label="Audit log">
          <THead><TR><TH>Action</TH><TH>Entity</TH><TH>Actor</TH><TH>Request</TH><TH>When</TH></TR></THead>
          <TBody>
            {rows.map((log) => (
              <TR key={log.id}>
                <TD>
                  <p className="font-semibold text-ink">{log.action}</p>
                  {log.before || log.after ? (
                    <details>
                      <summary className="cursor-pointer text-xs text-primary">View diff</summary>
                      <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap break-words text-xs text-muted">
                        {JSON.stringify({ before: log.before, after: log.after }, null, 2)}
                      </pre>
                    </details>
                  ) : null}
                </TD>
                <TD>
                  <Badge tone="outline">{log.entity_type}</Badge>
                  <p className="mt-1 font-mono text-xs text-muted">{log.entity_id ?? "—"}</p>
                </TD>
                <TD>
                  <p className="font-mono text-xs">{log.actor_id?.slice(0, 8) ?? "system"}</p>
                  <p className="text-xs text-muted">{log.actor_role ?? "—"}</p>
                </TD>
                <TD className="text-xs text-muted">
                  <p className="font-mono">{log.request_id ?? "—"}</p>
                  <p>{log.ip_address ?? ""}</p>
                </TD>
                <TD className="text-xs text-muted">{formatDateTime(log.created_at)}</TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Audit entries" /> : null}
    </AuthGuard>
  );
}
