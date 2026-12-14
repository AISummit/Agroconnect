"use client";

import { useEffect, useMemo, useState } from "react";
import { Save } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Textarea } from "@/components/ui/textarea";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useAdminConfig, useUpdateAdminConfig } from "@/lib/hooks/admin";
import { errorMessage } from "@/lib/api/client";
import { formatDateTime } from "@/lib/utils";
import type { PlatformConfig } from "@/lib/api/types";

export default function AdminConfigPage() {
  const config = useAdminConfig();
  const update = useUpdateAdminConfig();
  const { toast } = useToast();
  const rows = useMemo(() => {
    const data = config.data;
    if (!data) return [] as PlatformConfig[];
    if (Array.isArray(data)) return data as PlatformConfig[];
    if (Array.isArray(data.items)) return data.items;
    return Object.entries(data).map(([key, value]) => ({
      key,
      value,
      description: null,
    })) as PlatformConfig[];
  }, [config.data]);

  const [editing, setEditing] = useState<string | null>(null);
  const [draft, setDraft] = useState("");

  useEffect(() => setEditing(null), [config.data]);

  async function save(key: string, description?: string | null) {
    let value: unknown = draft;
    try {
      value = JSON.parse(draft);
    } catch {
      // Non-JSON values are sent as plain text; the API validates the type.
    }
    try {
      await update.mutateAsync({ key, value, description: description ?? undefined });
      toast({ title: `Configuration saved: ${key}`, tone: "success" });
      setEditing(null);
    } catch (err) {
      toast({ title: "Could not save configuration", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <AuthGuard permission="admin:config">
      <PageHeader title="Platform configuration" description="Values are stored by key. The API validates each key; changes are attributed to you." actions={<Badge tone="outline">{rows.length} keys</Badge>} />

      {config.isLoading ? (
        <Skeleton className="h-64 w-full" />
      ) : config.isError ? (
        <ErrorState error={config.error} onRetry={() => void config.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No configuration" description="The configuration endpoint returned no keys." />
      ) : (
        <Card>
          <CardHeader title="Keys" description="Edit a value as JSON where possible; plain text is sent as-is." />
          <CardContent>
            <TableWrap label="Platform configuration">
              <THead><TR><TH>Key</TH><TH>Value</TH><TH>Description</TH><TH>Updated</TH><TH>Actions</TH></TR></THead>
              <TBody>
                {rows.map((row) => (
                  <TR key={row.key}>
                    <TD><span className="font-mono text-xs">{row.key}</span></TD>
                    <TD className="max-w-72">
                      {editing === row.key ? (
                        <Textarea label={`Value for ${row.key}`} value={draft} onChange={(e) => setDraft(e.target.value)} maxLength={4000} />
                      ) : (
                        <pre className="max-h-24 overflow-auto whitespace-pre-wrap break-words text-xs text-muted">
                          {typeof row.value === "string" ? row.value : JSON.stringify(row.value, null, 2)}
                        </pre>
                      )}
                    </TD>
                    <TD className="text-xs text-muted">{row.description ?? "—"}</TD>
                    <TD className="text-xs text-muted">{formatDateTime(row.updated_at)}</TD>
                    <TD>
                      {editing === row.key ? (
                        <div className="flex gap-1.5">
                          <Button size="sm" onClick={() => save(row.key, row.description)} loading={update.isPending}><Save className="size-3.5" aria-hidden="true" /> Save</Button>
                          <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>Cancel</Button>
                        </div>
                      ) : (
                        <Button size="sm" variant="outline" onClick={() => {
                          setEditing(row.key);
                          setDraft(typeof row.value === "string" ? row.value : JSON.stringify(row.value, null, 2));
                        }}>Edit</Button>
                      )}
                    </TD>
                  </TR>
                ))}
              </TBody>
            </TableWrap>
          </CardContent>
        </Card>
      )}
      <p className="mt-2 text-xs text-muted">Secrets are not shown unredacted by the API. Shortfall in a key means the backend has not registered it yet.</p>
    </AuthGuard>
  );
}
