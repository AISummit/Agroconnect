"use client";

import { useState } from "react";
import { Search, ShieldCheck, UserX } from "lucide-react";
import { AuthGuard } from "@/components/auth-guard";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { ConfirmDialog } from "@/components/ui/modal";
import { SkeletonTable } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { TableWrap, THead, TBody, TR, TH, TD } from "@/components/ui/table";
import { useToast } from "@/components/ui/toast";
import { useAdminUsers, useReactivateUser, useSuspendUser, useUpdateAdminUser, useVerifyUser } from "@/lib/hooks/admin";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { useDebouncedValue } from "@/lib/hooks/helpers";
import { ROLE_LABELS } from "@/lib/constants";
import { formatDate, relativeTime } from "@/lib/utils";
import type { AdminUser } from "@/lib/api/types";

const ROLES = Object.entries(ROLE_LABELS).map(([value, label]) => ({ value, label }));

export default function AdminUsersPage() {
  const [q, setQ] = useState("");
  const [role, setRole] = useState("");
  const [status, setStatus] = useState("");
  const [page, setPage] = useState(1);
  const [suspendFor, setSuspendFor] = useState<AdminUser | null>(null);
  const [reason, setReason] = useState("");
  const { toast } = useToast();
  const search = useDebouncedValue(q);

  const users = useAdminUsers({ q: search || undefined, role: role || undefined, status: status || undefined, page, per_page: 20 });
  const update = useUpdateAdminUser();
  const suspend = useSuspendUser();
  const reactivate = useReactivateUser();
  const verify = useVerifyUser();

  const rows = itemsOf(users.data);
  const metaPage = metaOf(users.data);

  async function act(run: () => Promise<unknown>, message: string) {
    try {
      await run();
      toast({ title: message, tone: "success" });
    } catch (err) {
      toast({ title: "Action failed", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <AuthGuard roles={["admin", "support_officer"]}>
      <PageHeader title="Users" description="Roles, verification state and suspensions. Every change is audited by the API." />

      <Card className="mb-4">
        <CardContent className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <Input label="Search" placeholder="Name, email or phone" value={q} onChange={(e) => { setQ(e.target.value); setPage(1); }} icon={<Search className="size-4" />} />
          <Select label="Role" value={role} onChange={(e) => { setRole(e.target.value); setPage(1); }} placeholder="All roles" options={ROLES} />
          <Select label="Status" value={status} onChange={(e) => { setStatus(e.target.value); setPage(1); }} placeholder="Any status" options={[{ value: "active", label: "Active" }, { value: "suspended", label: "Suspended" }]} />
          <div className="flex items-end"><Button variant="outline" fullWidth onClick={() => { setQ(""); setRole(""); setStatus(""); setPage(1); }}>Clear</Button></div>
        </CardContent>
      </Card>

      {users.isLoading ? (
        <SkeletonTable rows={8} cols={5} />
      ) : users.isError ? (
        <ErrorState error={users.error} onRetry={() => void users.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState title="No users" description="No users match these filters." />
      ) : (
        <TableWrap label="Users">
          <THead><TR><TH>User</TH><TH>Role</TH><TH>Verification</TH><TH>Status</TH><TH>Last login</TH><TH>Actions</TH></TR></THead>
          <TBody>
            {rows.map((user) => (
              <TR key={user.id}>
                <TD>
                  <p className="font-semibold text-ink">{user.full_name}</p>
                  <p className="text-xs text-muted">{user.email ?? user.phone ?? user.id.slice(0, 8)}</p>
                </TD>
                <TD>
                  <Select
                    label="Role"
                    value={user.role}
                    onChange={(e) => act(() => update.mutateAsync({ id: user.id, role: e.target.value }), "Role updated")}
                    options={ROLES}
                    className="min-w-40"
                  />
                </TD>
                <TD>
                  <Badge tone={user.verification_status === "verified" ? "success" : user.verification_status === "rejected" ? "danger" : "warning"}>
                    {user.verification_status ?? (user.is_verified ? "verified" : "pending")}
                  </Badge>
                </TD>
                <TD>
                  <Badge tone={user.is_active === false ? "danger" : "success"}>{user.is_active === false ? "Suspended" : "Active"}</Badge>
                  <p className="mt-0.5 text-xs text-muted">Joined {formatDate(user.created_at)}</p>
                </TD>
                <TD>{relativeTime(user.last_login_at)}</TD>
                <TD>
                  <div className="flex flex-wrap gap-1.5">
                    <Button size="sm" variant="outline" loading={verify.isPending} onClick={() => act(() => verify.mutateAsync(user.id), "User verified")}>
                      <ShieldCheck className="size-3.5" aria-hidden="true" /> Verify
                    </Button>
                    {user.is_active === false ? (
                      <Button size="sm" variant="outline" loading={reactivate.isPending} onClick={() => act(() => reactivate.mutateAsync(user.id), "User reactivated")}>
                        Reactivate
                      </Button>
                    ) : (
                      <Button size="sm" variant="ghost" onClick={() => setSuspendFor(user)}>
                        <UserX className="size-3.5" aria-hidden="true" /> Suspend
                      </Button>
                    )}
                  </div>
                </TD>
              </TR>
            ))}
          </TBody>
        </TableWrap>
      )}

      {metaPage ? <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Users" /> : null}

      <ConfirmDialog
        open={!!suspendFor}
        onClose={() => setSuspendFor(null)}
        onConfirm={async () => {
          if (!suspendFor) return;
          await act(() => suspend.mutateAsync({ id: suspendFor.id, reason: reason || undefined }), "User suspended");
          setSuspendFor(null);
          setReason("");
        }}
        title={suspendFor ? `Suspend ${suspendFor.full_name}?` : "Suspend user"}
        description={reason || "The user cannot sign in until reactivated. This is audited."}
        confirmLabel="Suspend"
        destructive
        loading={suspend.isPending}
      />
      <div className="mt-2 flex flex-wrap items-center gap-2">
        <Input label="Suspension reason" value={reason} onChange={(e) => setReason(e.target.value)} optional hint="Recorded on the audit entry." />
      </div>
    </AuthGuard>
  );
}
