"use client";

import { useState } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AuthProvider, useAuth } from "@/lib/auth/auth-context";
import { ToastProvider } from "@/components/ui/toast";
import { useLowDataPreference } from "@/lib/hooks/users";

function LowDataSync() {
  const { status } = useAuth();
  useLowDataPreference(status === "authenticated");
  return null;
}

export function Providers({ children }: { children: React.ReactNode }) {
  const [queryClient] = useState(
    () =>
      new QueryClient({
        defaultOptions: {
          queries: {
            retry: 1,
            refetchOnWindowFocus: false,
            staleTime: 30_000,
          },
          mutations: { retry: 0 },
        },
      }),
  );

  return (
    <QueryClientProvider client={queryClient}>
      <AuthProvider>
        <ToastProvider>
          <LowDataSync />
          {children}
        </ToastProvider>
      </AuthProvider>
    </QueryClientProvider>
  );
}
