import Link from "next/link";
import { Construction, PlugZap } from "lucide-react";
import { cn } from "@/lib/utils";

/**
 * Honest placeholder for a module whose backend endpoint is not implemented yet.
 * Never invent numbers here: state which endpoint is missing and what the panel
 * will show once it exists.
 */
export function ModuleNotAvailable({
  title,
  endpoint,
  description,
  expected,
  className,
  compact,
}: {
  title: string;
  endpoint: string;
  description?: React.ReactNode;
  expected?: string[];
  className?: string;
  compact?: boolean;
}) {
  return (
    <div
      className={cn(
        "rounded-xl border border-dashed border-line bg-surface-elevated/70 px-4 py-5",
        compact ? "py-4" : "sm:px-5",
        className,
      )}
    >
      <div className="flex items-start gap-3">
        <span className="flex size-9 shrink-0 items-center justify-center rounded-lg bg-forest-50 text-primary" aria-hidden="true">
          <Construction className="size-5" />
        </span>
        <div className="min-w-0">
          <p className="text-base font-semibold text-ink">{title}</p>
          <p className="mt-0.5 text-sm text-muted">
            {description ?? "This module is not yet available from the API."} No placeholder figures are shown.
          </p>
          <p className="mt-2 inline-flex items-center gap-1.5 rounded-md bg-surface-sunken px-2 py-1 font-mono text-xs text-ink">
            <PlugZap className="size-3.5" aria-hidden="true" />
            {endpoint}
          </p>
          {expected?.length ? (
            <ul className="mt-2 list-disc space-y-0.5 pl-5 text-xs text-muted">
              {expected.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : null}
        </div>
      </div>
    </div>
  );
}

/** Compact inline banner used inside cards when one panel is unavailable. */
export function AvailabilityNote({
  children,
  tone = "warning",
}: {
  children: React.ReactNode;
  tone?: "warning" | "info";
}) {
  return (
    <p
      className={cn(
        "rounded-md px-2.5 py-1.5 text-xs",
        tone === "warning" ? "bg-warning-soft text-warning" : "bg-info-soft text-info",
      )}
    >
      {children}
    </p>
  );
}

/** "See the full module" link used by dashboard cards. */
export function ModuleLink({ href, children }: { href: string; children: React.ReactNode }) {
  return (
    <Link href={href} className="text-sm font-semibold text-primary underline">
      {children}
    </Link>
  );
}
