"use client";

import { forwardRef } from "react";
import { Loader2 } from "lucide-react";
import { cn } from "@/lib/utils";

export type ButtonVariant = "primary" | "secondary" | "outline" | "ghost" | "danger" | "accent";
export type ButtonSize = "sm" | "md" | "lg";

export function buttonStyles(variant: ButtonVariant = "primary", size: ButtonSize = "md", className?: string) {
  const base =
    "inline-flex items-center justify-center gap-2 rounded-lg font-semibold transition-colors disabled:cursor-not-allowed disabled:opacity-60 focus-visible:outline-3 focus-visible:outline-offset-2";
  const sizes: Record<ButtonSize, string> = {
    sm: "min-h-9 px-3 py-1.5 text-sm",
    md: "min-h-11 px-4 py-2.5 text-base",
    lg: "min-h-13 px-6 py-3 text-lg",
  };
  const variants: Record<ButtonVariant, string> = {
    primary: "bg-primary text-primary-ink hover:bg-primary-hover active:bg-forest-900",
    secondary: "bg-forest-100 text-forest-800 hover:bg-forest-200",
    outline: "border-2 border-primary/30 bg-surface-elevated text-primary hover:border-primary hover:bg-forest-50",
    ghost: "text-ink hover:bg-forest-50",
    danger: "bg-danger text-white hover:bg-red-800",
    accent: "bg-accent text-white hover:bg-fresh-600",
  };
  return cn(base, sizes[size], variants[variant], className);
}

export interface ButtonProps extends React.ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  size?: ButtonSize;
  loading?: boolean;
  loadingLabel?: string;
  fullWidth?: boolean;
}

export const Button = forwardRef<HTMLButtonElement, ButtonProps>(function Button(
  { variant = "primary", size = "md", loading, loadingLabel = "Working…", fullWidth, className, children, disabled, type = "button", ...props },
  ref,
) {
  return (
    <button
      ref={ref}
      type={type}
      className={buttonStyles(variant, size, cn(fullWidth && "w-full", className))}
      disabled={disabled || loading}
      aria-busy={loading || undefined}
      {...props}
    >
      {loading ? <Loader2 className="size-4 animate-spin" aria-hidden="true" /> : null}
      {loading ? loadingLabel : children}
    </button>
  );
});
