"use client";

import { keepPreviousData, useMutation, useQuery, useQueryClient, type QueryKey } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { api, type QueryParams, type RequestOptions } from "../api/client";

export interface ApiQueryOptions {
  params?: QueryParams;
  enabled?: boolean;
  staleTime?: number;
  refetchInterval?: number | false;
  retry?: number;
  keepPrevious?: boolean;
}

export function useApiQuery<T>(key: QueryKey, path: string | null, options: ApiQueryOptions & { select?: (data: T) => T } = {}) {
  return useQuery<T>({
    queryKey: key,
    queryFn: ({ signal }) => api.get<T>(path as string, { signal, params: options.params }),
    select: options.select,
    enabled: !!path && options.enabled !== false,
    staleTime: options.staleTime ?? 30_000,
    refetchInterval: options.refetchInterval ?? false,
    retry: options.retry ?? 1,
    placeholderData: options.keepPrevious ? keepPreviousData : undefined,
  });
}

export function useApiResource<T>(
  key: QueryKey,
  path: string | null,
  options: Omit<RequestOptions, "method" | "body" | "signal"> & { enabled?: boolean; staleTime?: number; refetchInterval?: number | false } = {},
) {
  const { enabled, staleTime, refetchInterval, ...requestOptions } = options;
  return useQuery<T>({
    queryKey: key,
    queryFn: ({ signal }) => api.get<T>(path as string, { ...requestOptions, signal }),
    enabled: !!path && enabled !== false,
    staleTime: staleTime ?? 30_000,
    refetchInterval: refetchInterval ?? false,
    retry: 1,
  });
}

export function useApiMutation<TData, TVars = void>(
  mutationFn: (vars: TVars) => Promise<TData>,
  invalidate: QueryKey[] = [],
) {
  const queryClient = useQueryClient();
  return useMutation<TData, Error, TVars>({
    mutationFn,
    onSuccess: () => {
      for (const key of invalidate) {
        void queryClient.invalidateQueries({ queryKey: key });
      }
    },
  });
}

export function useDebouncedValue<T>(value: T, delay = 350): T {
  const [debounced, setDebounced] = useState(value);
  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);
  return debounced;
}

export function asPageParams(params?: QueryParams): RequestOptions["params"] {
  return params;
}

export type { QueryParams };
