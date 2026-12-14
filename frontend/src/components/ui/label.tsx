import { cn } from "@/lib/utils";

/**
 * Standalone form label. `Input`/`Select`/`Textarea` render their own label, so use
 * this only when you compose raw controls (radio groups, switches, custom widgets)
 * and need the same typography, required marker and optional hint treatment.
 */
export function Label({
  htmlFor,
  children,
  required,
  optional,
  hint,
  className,
}: {
  htmlFor?: string;
  children: React.ReactNode;
  required?: boolean;
  optional?: boolean;
  hint?: string;
  className?: string;
}) {
  return (
    <label htmlFor={htmlFor} className={cn("mb-1.5 block text-sm font-semibold text-ink", className)}>
      {children}
      {optional ? <span className="ml-1 font-normal text-muted">(optional)</span> : null}
      {required ? (
        <span className="ml-1 text-danger" aria-hidden="true">
          *
        </span>
      ) : null}
      {hint ? <span className="mt-0.5 block text-xs font-normal text-muted">{hint}</span> : null}
    </label>
  );
}

/** Groups a control with its hint and error text, wiring the aria-describedby ids. */
export function Field({
  id,
  label,
  hint,
  error,
  required,
  optional,
  children,
  className,
}: {
  id: string;
  label: string;
  hint?: string;
  error?: string;
  required?: boolean;
  optional?: boolean;
  children: React.ReactNode;
  className?: string;
}) {
  const hintId = hint ? `${id}-hint` : undefined;
  const errorId = error ? `${id}-error` : undefined;
  return (
    <div className={cn("w-full", className)}>
      <Label htmlFor={id} required={required} optional={optional}>
        {label}
      </Label>
      {children}
      {hint ? (
        <p id={hintId} className="mt-1 text-sm text-muted">
          {hint}
        </p>
      ) : null}
      {error ? (
        <p id={errorId} role="alert" className="mt-1 text-sm font-medium text-danger">
          {error}
        </p>
      ) : null}
    </div>
  );
}
