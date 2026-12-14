import { cn } from "@/lib/utils";

export function StatCard({
  label,
  value,
  unit,
  hint,
  tone = "default",
  icon,
  footer,
  loading,
}: {
  label: string;
  value: React.ReactNode;
  unit?: string;
  hint?: React.ReactNode;
  tone?: "default" | "primary" | "warning" | "danger";
  icon?: React.ReactNode;
  footer?: React.ReactNode;
  loading?: boolean;
}) {
  return (
    <div
      className={cn(
        "rounded-xl border bg-surface-elevated p-4 card-shadow",
        tone === "default" && "border-line",
        tone === "primary" && "border-forest-200 bg-forest-50/60",
        tone === "warning" && "border-amber-200 bg-warning-soft/50",
        tone === "danger" && "border-red-200 bg-danger-soft/50",
      )}
    >
      <div className="flex items-start justify-between gap-2">
        <p className="text-sm font-semibold uppercase tracking-wide text-muted">{label}</p>
        {icon ? <span className="text-primary" aria-hidden="true">{icon}</span> : null}
      </div>
      {loading ? (
        <div className="mt-3 h-9 w-24 animate-pulse rounded bg-forest-100" aria-hidden="true" />
      ) : (
        <p className="mt-2 font-display text-3xl font-semibold leading-tight text-ink">
          {value}
          {unit ? <span className="ml-1 text-base font-sans font-medium text-muted">{unit}</span> : null}
        </p>
      )}
      {hint ? <div className="mt-1 text-sm text-muted">{hint}</div> : null}
      {footer ? <div className="mt-3 border-t border-line pt-2 text-xs text-muted">{footer}</div> : null}
    </div>
  );
}
