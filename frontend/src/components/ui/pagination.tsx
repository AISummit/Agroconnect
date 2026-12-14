"use client";

import { ChevronLeft, ChevronRight } from "lucide-react";
import { cn } from "@/lib/utils";

export function Pagination({
  page,
  pages,
  total,
  perPage,
  onChange,
  label = "Results",
}: {
  page: number;
  pages: number;
  total: number;
  perPage?: number;
  onChange: (page: number) => void;
  label?: string;
}) {
  if (!pages || pages <= 0) return null;
  const from = perPage ? (page - 1) * perPage + 1 : undefined;
  const to = perPage ? Math.min(page * perPage, total) : undefined;
  return (
    <nav aria-label={`${label} pagination`} className="flex flex-wrap items-center justify-between gap-3 pt-3">
      <p className="text-sm text-muted" aria-live="polite">
        {from && to ? (
          <>Showing <strong className="text-ink">{from}–{to}</strong> of <strong className="text-ink">{total}</strong></>
        ) : (
          <>Page {page} of {pages}</>
        )}
      </p>
      <div className="flex items-center gap-2">
        <button
          type="button"
          onClick={() => onChange(page - 1)}
          disabled={page <= 1}
          className={cn(
            "inline-flex min-h-10 items-center gap-1 rounded-lg border-2 border-line px-3 text-sm font-semibold",
            page <= 1 ? "cursor-not-allowed opacity-50" : "hover:border-primary hover:text-primary",
          )}
        >
          <ChevronLeft className="size-4" aria-hidden="true" />
          Previous
        </button>
        <span className="px-1 text-sm font-semibold text-ink">
          {page} / {pages}
        </span>
        <button
          type="button"
          onClick={() => onChange(page + 1)}
          disabled={page >= pages}
          className={cn(
            "inline-flex min-h-10 items-center gap-1 rounded-lg border-2 border-line px-3 text-sm font-semibold",
            page >= pages ? "cursor-not-allowed opacity-50" : "hover:border-primary hover:text-primary",
          )}
        >
          Next
          <ChevronRight className="size-4" aria-hidden="true" />
        </button>
      </div>
    </nav>
  );
}
