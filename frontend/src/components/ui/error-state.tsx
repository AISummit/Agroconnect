"use client";

import { AlertTriangle, RotateCw } from "lucide-react";
import { errorMessage, ApiError } from "@/lib/api/client";
import { Button } from "./button";
import { cn } from "@/lib/utils";

export function ErrorState({
  error,
  onRetry,
  title = "We could not load this",
  className,
  compact,
}: {
  error: unknown;
  onRetry?: () => void;
  title?: string;
  className?: string;
  compact?: boolean;
}) {
  const apiError = error instanceof ApiError ? error : null;
  const isMissing = apiError?.isNotFound;
  return (
    <div
      role="alert"
      className={cn(
        "rounded-xl border border-red-200 bg-danger-soft/60 px-4 py-5 text-left",
        compact ? "py-3" : "sm:px-6",
        className,
      )}
    >
      <div className="flex items-start gap-3">
        <AlertTriangle className="mt-0.5 size-5 shrink-0 text-danger" aria-hidden="true" />
        <div className="min-w-0 flex-1">
          <p className="font-semibold text-ink">
            {isMissing ? "Not found" : title}
          </p>
          <p className="mt-1 text-sm text-muted">{errorMessage(error)}</p>
          {apiError?.requestId ? (
            <p className="mt-1 text-xs text-muted">Request reference: {apiError.requestId}</p>
          ) : null}
          {apiError?.isUnavailable ? (
            <p className="mt-1 text-xs text-muted">
              The API may still be starting. This is a transport problem, not an empty result.
            </p>
          ) : null}
          {onRetry ? (
            <Button variant="outline" size="sm" className="mt-3" onClick={onRetry}>
              <RotateCw className="size-4" aria-hidden="true" />
              Try again
            </Button>
          ) : null}
        </div>
      </div>
    </div>
  );
}
