"use client";

import { forwardRef, useId } from "react";
import { cn } from "@/lib/utils";

export interface TextareaProps extends React.TextareaHTMLAttributes<HTMLTextAreaElement> {
  label: string;
  hint?: string;
  error?: string;
  optional?: boolean;
  maxLength?: number;
}

export const Textarea = forwardRef<HTMLTextAreaElement, TextareaProps>(function Textarea(
  { label, hint, error, optional, className, id, required, maxLength, value, ...props },
  ref,
) {
  const generated = useId();
  const areaId = id || generated;
  const length = typeof value === "string" ? value.length : undefined;
  return (
    <div className="w-full">
      <label htmlFor={areaId} className="mb-1.5 block text-sm font-semibold text-ink">
        {label}
        {optional ? <span className="ml-1 font-normal text-muted">(optional)</span> : null}
        {required ? <span className="ml-1 text-danger" aria-hidden="true">*</span> : null}
      </label>
      <textarea
        ref={ref}
        id={areaId}
        required={required}
        value={value}
        maxLength={maxLength}
        aria-invalid={error ? true : undefined}
        aria-describedby={error ? `${areaId}-error` : hint ? `${areaId}-hint` : undefined}
        className={cn(
          "min-h-28 w-full rounded-lg border-2 border-line bg-surface-elevated px-3 py-2 text-base text-ink placeholder:text-muted/70 focus:border-focus focus:outline-none",
          error && "border-danger",
          className,
        )}
        {...props}
      />
      <div className="mt-1 flex flex-wrap items-start justify-between gap-2">
        <div>
          {hint ? <p id={`${areaId}-hint`} className="text-sm text-muted">{hint}</p> : null}
          {error ? (
            <p id={`${areaId}-error`} role="alert" className="text-sm font-medium text-danger">
              {error}
            </p>
          ) : null}
        </div>
        {maxLength && length !== undefined ? (
          <p className="text-xs text-muted" aria-live="polite">
            {length}/{maxLength}
          </p>
        ) : null}
      </div>
    </div>
  );
});
