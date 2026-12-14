import { cn } from "@/lib/utils";
import { titleCase } from "@/lib/utils";
import { STATUS_TONES } from "@/lib/constants";

export type BadgeTone = "neutral" | "success" | "warning" | "danger" | "info" | "outline";

const tones: Record<BadgeTone, string> = {
  neutral: "bg-surface-sunken text-ink border-line",
  success: "bg-accent-soft text-forest-800 border-forest-200",
  warning: "bg-warning-soft text-warning border-amber-300",
  danger: "bg-danger-soft text-danger border-red-200",
  info: "bg-info-soft text-info border-blue-200",
  outline: "bg-transparent text-muted border-line",
};

export function Badge({
  children,
  tone = "neutral",
  className,
  icon,
}: {
  children: React.ReactNode;
  tone?: BadgeTone;
  className?: string;
  icon?: React.ReactNode;
}) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1 rounded-full border px-2.5 py-0.5 text-xs font-semibold tracking-wide",
        tones[tone],
        className,
      )}
    >
      {icon}
      {children}
    </span>
  );
}

export function StatusBadge({ status, className }: { status: string | null | undefined; className?: string }) {
  if (!status) return <Badge tone="outline" className={className}>Unknown</Badge>;
  const tone = STATUS_TONES[status] ?? "neutral";
  return (
    <Badge tone={tone} className={className}>
      {titleCase(status)}
    </Badge>
  );
}

export function DemoBadge() {
  return <Badge tone="outline" className="border-dashed">Demo data</Badge>;
}

export function EstimateBadge({ estimate }: { estimate?: boolean }) {
  return estimate ? (
    <Badge tone="warning">Estimate</Badge>
  ) : (
    <Badge tone="success">Measured</Badge>
  );
}
