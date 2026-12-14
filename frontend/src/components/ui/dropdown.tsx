"use client";

import { createContext, useContext, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { MoreHorizontal } from "lucide-react";
import { cn } from "@/lib/utils";

interface DropdownContextValue {
  open: boolean;
  setOpen: (next: boolean) => void;
  close: () => void;
  menuId: string;
}

const DropdownContext = createContext<DropdownContextValue | null>(null);

function useDropdown() {
  const ctx = useContext(DropdownContext);
  if (!ctx) throw new Error("Dropdown components must be used inside <Dropdown>");
  return ctx;
}

/**
 * Small, dependency-free menu primitive (no Radix). Closes on outside click and
 * Escape, and returns focus to the trigger so keyboard users are not stranded.
 */
export function Dropdown({
  trigger,
  children,
  align = "end",
  className,
  menuLabel = "Actions",
}: {
  trigger?: React.ReactNode;
  children: React.ReactNode;
  align?: "start" | "end";
  className?: string;
  menuLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const wrapperRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuId = useRef(`dropdown-${Math.random().toString(36).slice(2, 9)}`).current;

  useEffect(() => {
    if (!open) return;
    function onPointerDown(event: MouseEvent) {
      if (wrapperRef.current && !wrapperRef.current.contains(event.target as Node)) setOpen(false);
    }
    function onKeyDown(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setOpen(false);
        triggerRef.current?.focus();
      }
    }
    document.addEventListener("mousedown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <DropdownContext.Provider value={{ open, setOpen, close: () => setOpen(false), menuId }}>
      <div className={cn("relative inline-block text-left", className)} ref={wrapperRef}>
        <button
          ref={triggerRef}
          type="button"
          aria-haspopup="menu"
          aria-expanded={open}
          aria-controls={open ? menuId : undefined}
          onClick={() => setOpen(!open)}
          className="inline-flex min-h-10 items-center gap-1.5 rounded-lg border border-line bg-surface-elevated px-2.5 text-sm font-semibold text-ink hover:bg-surface-sunken"
        >
          {trigger ?? (
            <>
              <MoreHorizontal className="size-4" aria-hidden="true" />
              <span className="sr-only">{menuLabel}</span>
            </>
          )}
        </button>
        {open ? (
          <div
            id={menuId}
            role="menu"
            aria-label={menuLabel}
            className={cn(
              "absolute z-50 mt-2 w-56 rounded-xl border border-line bg-surface-elevated py-1.5 card-shadow",
              align === "end" ? "right-0" : "left-0",
            )}
          >
            {children}
          </div>
        ) : null}
      </div>
    </DropdownContext.Provider>
  );
}

const itemClasses =
  "flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-ink hover:bg-surface-sunken disabled:cursor-not-allowed disabled:opacity-60";

export function DropdownItem({
  children,
  onSelect,
  href,
  danger,
  disabled,
  icon,
}: {
  children: React.ReactNode;
  onSelect?: () => void;
  href?: string;
  danger?: boolean;
  disabled?: boolean;
  icon?: React.ReactNode;
}) {
  const { close } = useDropdown();
  const className = cn(itemClasses, danger && "text-danger");
  if (href) {
    return (
      <Link href={href} role="menuitem" className={className} onClick={close}>
        {icon}
        {children}
      </Link>
    );
  }
  return (
    <button
      type="button"
      role="menuitem"
      disabled={disabled}
      className={className}
      onClick={() => {
        onSelect?.();
        close();
      }}
    >
      {icon}
      {children}
    </button>
  );
}

export function DropdownLabel({ children }: { children: React.ReactNode }) {
  return <p className="px-3 pb-1 pt-1.5 text-xs font-bold uppercase tracking-wide text-muted">{children}</p>;
}

export function DropdownSeparator() {
  return <div role="separator" className="my-1.5 border-t border-line" />;
}
