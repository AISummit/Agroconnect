"use client";

import { useState } from "react";
import Link from "next/link";
import { Bell, CheckCheck, Settings2 } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Select } from "@/components/ui/select";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { Pagination } from "@/components/ui/pagination";
import { useToast } from "@/components/ui/toast";
import { useMarkAllRead, useMarkNotificationRead, useNotifications, useUnreadCount } from "@/lib/hooks/notifications";
import { itemsOf, metaOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { cn, formatDateTime, relativeTime, titleCase } from "@/lib/utils";

export default function NotificationsPage() {
  const [unreadOnly, setUnreadOnly] = useState(false);
  const [category, setCategory] = useState("");
  const [page, setPage] = useState(1);
  const notifications = useNotifications({ unread: unreadOnly || undefined, category: category || undefined, page, per_page: 20 });
  const unread = useUnreadCount();
  const markRead = useMarkNotificationRead();
  const markAll = useMarkAllRead();
  const { toast } = useToast();

  const rows = itemsOf(notifications.data);
  const metaPage = metaOf(notifications.data);
  const unreadCount = unread.data?.unread_count ?? unread.data?.unread ?? unread.data?.count ?? 0;

  async function mark(id: string) {
    try {
      await markRead.mutateAsync(id);
    } catch (err) {
      toast({ title: "Could not mark as read", description: errorMessage(err), tone: "error" });
    }
  }

  async function markEverything() {
    try {
      await markAll.mutateAsync();
      toast({ title: "All notifications marked read", tone: "success" });
    } catch (err) {
      toast({ title: "Could not mark all read", description: errorMessage(err), tone: "error" });
    }
  }

  return (
    <>
      <PageHeader
        title="Notifications"
        description="In-app notifications from orders, quotes, deliveries, risk alerts and the agents."
        actions={
          <>
            <Badge tone={unreadCount > 0 ? "danger" : "neutral"}>{unreadCount} unread</Badge>
            <Button variant="outline" onClick={markEverything} loading={markAll.isPending}>
              <CheckCheck className="size-4" aria-hidden="true" /> Mark all read
            </Button>
            <Link href="/settings#preferences" className="inline-flex min-h-11 items-center gap-1 rounded-lg border-2 border-primary/30 px-3 font-semibold text-primary hover:border-primary">
              <Settings2 className="size-4" aria-hidden="true" /> Preferences
            </Link>
          </>
        }
      />

      <div className="mb-4 flex flex-wrap items-end gap-3 rounded-xl border border-line bg-surface-elevated p-4">
        <Select
          label="Category"
          value={category}
          onChange={(e) => { setCategory(e.target.value); setPage(1); }}
          placeholder="All categories"
          options={["orders", "quotes", "logistics", "market", "risk", "ai", "account", "general"].map((c) => ({ value: c, label: titleCase(c) }))}
        />
        <label className="flex min-h-11 items-center gap-2 text-sm font-medium text-ink">
          <input type="checkbox" checked={unreadOnly} onChange={(e) => { setUnreadOnly(e.target.checked); setPage(1); }} className="size-4 accent-forest-600" />
          Unread only
        </label>
      </div>

      {notifications.isLoading ? (
        <div className="space-y-2" aria-busy="true">
          {Array.from({ length: 6 }).map((_, i) => <Skeleton key={i} className="h-16 w-full" />)}
        </div>
      ) : notifications.isError ? (
        <ErrorState error={notifications.error} onRetry={() => void notifications.refetch()} />
      ) : rows.length === 0 ? (
        <EmptyState
          title="No notifications"
          description={unreadOnly ? "You have read everything in this category." : "Notifications appear when something happens on your orders, quotes or deliveries."}
          icon={<Bell className="size-6" aria-hidden="true" />}
        />
      ) : (
        <ul className="space-y-2">
          {rows.map((notification) => {
            const isUnread = !notification.read_at;
            return (
              <li key={notification.id}>
                <Card className={cn(isUnread && "border-forest-300 bg-forest-50/40")}>
                  <CardContent className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <p className="text-sm font-semibold text-ink">{notification.title}</p>
                        {isUnread ? <Badge tone="success">New</Badge> : null}
                        {notification.category ? <Badge tone="outline">{titleCase(notification.category)}</Badge> : null}
                      </div>
                      <p className="mt-1 whitespace-pre-line text-sm text-muted">{notification.body}</p>
                      <p className="mt-1 text-xs text-muted">
                        {relativeTime(notification.created_at)} · {formatDateTime(notification.created_at)}
                        {notification.channel ? ` · ${titleCase(notification.channel)}` : ""}
                      </p>
                    </div>
                    <div className="flex flex-col items-end gap-1">
                      {isUnread ? (
                        <Button size="sm" variant="outline" onClick={() => mark(notification.id)} loading={markRead.isPending}>
                          Mark read
                        </Button>
                      ) : (
                        <span className="text-xs text-muted">Read</span>
                      )}
                    </div>
                  </CardContent>
                </Card>
              </li>
            );
          })}
        </ul>
      )}

      {metaPage ? (
        <Pagination page={metaPage.page} pages={metaPage.pages} total={metaPage.total} perPage={metaPage.per_page} onChange={setPage} label="Notifications" />
      ) : null}
    </>
  );
}
