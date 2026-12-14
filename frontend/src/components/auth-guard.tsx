"use client";

import { useEffect } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useAuth } from "@/lib/auth/auth-context";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import type { Role } from "@/lib/api/types";

export function AuthGuard({
  children,
  roles,
  permission,
}: {
  children: React.ReactNode;
  roles?: Role[];
  permission?: string;
}) {
  const { status, user, hasPermission } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (status === "unauthenticated") {
      const next = typeof window !== "undefined" ? window.location.pathname : "";
      router.replace(`/login?next=${encodeURIComponent(next)}`);
    }
  }, [status, router]);

  if (status === "loading") {
    return (
      <div className="space-y-4" aria-busy="true" aria-live="polite">
        <span className="sr-only">Checking your session…</span>
        <Skeleton className="h-10 w-1/3" />
        <Skeleton className="h-40 w-full" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  if (status === "unauthenticated") {
    return (
      <div className="space-y-4" aria-busy="true">
        <Skeleton className="h-10 w-1/3" />
        <Skeleton className="h-40 w-full" />
      </div>
    );
  }

  if (roles && roles.length > 0 && user && !roles.includes(user.role as Role)) {
    return (
      <EmptyState
        title="Not available for your role"
        description={`This page is for ${roles.join(", ").replace(/_/g, " ")} accounts. You are signed in as ${String(user.role).replace(/_/g, " ")}.`}
        action={
          <Link href="/marketplace" className="text-sm font-semibold text-primary underline">
            Go to the marketplace
          </Link>
        }
      />
    );
  }

  if (permission && !hasPermission(permission)) {
    return (
      <EmptyState
        title="You do not have access"
        description={`Your account needs the "${permission}" permission to view this page.`}
        action={
          <Link href="/settings" className="text-sm font-semibold text-primary underline">
            View account settings
          </Link>
        }
      />
    );
  }

  return <>{children}</>;
}
