import { clamp, cn } from "@/lib/utils";

const tones = {
  primary: "bg-primary",
  accent: "bg-accent",
  warning: "bg-warning",
  danger: "bg-danger",
} as const;

/**
 * Determinate progress bar. `max` defaults to 100 so callers can pass a plain
 * percentage. The native `role="progressbar"` attributes keep it screen-reader
 * correct; the value is always clamped into the track.
 */
export function Progress({
  value,
  max = 100,
  label,
  showValue = false,
  tone = "primary",
  size = "md",
  className,
  valueText,
}: {
  value: number | null | undefined;
  max?: number;
  label?: string;
  showValue?: boolean;
  tone?: keyof typeof tones;
  size?: "sm" | "md";
  className?: string;
  valueText?: string;
}) {
  const safeMax = max > 0 ? max : 100;
  const raw = typeof value === "number" && Number.isFinite(value) ? value : 0;
  const percent = Math.round(clamp((raw / safeMax) * 100, 0, 100));
  return (
    <div className={cn("w-full", className)}>
      {label || showValue ? (
        <div className="mb-1 flex items-center justify-between gap-2 text-xs">
          {label ? <span className="font-semibold text-ink">{label}</span> : <span />}
          {showValue ? <span className="tabular-nums text-muted">{valueText ?? `${percent}%`}</span> : null}
        </div>
      ) : null}
      <div
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={safeMax}
        aria-valuenow={Math.round(clamp(raw, 0, safeMax))}
        aria-label={label}
        aria-valuetext={valueText}
        className={cn("w-full overflow-hidden rounded-full bg-surface-sunken", size === "sm" ? "h-1.5" : "h-2.5")}
      >
        <div
          className={cn("h-full rounded-full transition-[width] duration-300 motion-reduce:transition-none", tones[tone])}
          style={{ width: `${percent}%` }}
        />
      </div>
    </div>
  );
}
