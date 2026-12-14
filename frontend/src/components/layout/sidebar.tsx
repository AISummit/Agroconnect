"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Sprout, X } from "lucide-react";
import { NAV_SECTIONS, ROLE_LABELS } from "@/lib/constants";
import { useAuth } from "@/lib/auth/auth-context";
import { cn } from "@/lib/utils";
import { NavIcon } from "./nav-icon";
import type { Role } from "@/lib/api/types";

export function Logo({ compact }: { compact?: boolean }) {
  return (
    <span className="flex items-center gap-2">
      <span className="flex size-9 items-center justify-center rounded-lg bg-forest-500/20 text-forest-100" aria-hidden="true">
        <Sprout className="size-5" />
      </span>
      {!compact ? (
        <span className="leading-tight">
          <span className="block font-display text-base font-semibold tracking-wide text-white">AGROCONNECT</span>
          <span className="block text-[0.65rem] font-semibold uppercase tracking-[0.2em] text-forest-200">AI</span>
        </span>
      ) : null}
    </span>
  );
}

export function SidebarNav({ onNavigate, mobile }: { onNavigate?: () => void; mobile?: boolean }) {
  const pathname = usePathname();
  const { user } = useAuth();

  const sections = NAV_SECTIONS.map((section) => ({
    ...section,
    items: section.items.filter(
      (item) => !item.roles || (user && item.roles.includes(user.role as Role)),
    ),
  })).filter((section) => section.items.length > 0);

  return (
    <nav aria-label="Main navigation" className={cn("space-y-5", mobile ? "px-2 pb-8 pt-4" : "px-3 py-4")}>
      {sections.map((section) => (
        <div key={section.title}>
          <p className="px-3 pb-1 text-[0.65rem] font-bold uppercase tracking-[0.18em] text-forest-300/80">
            {section.title}
          </p>
          <ul className="space-y-0.5">
            {section.items.map((item) => {
              const baseHref = item.href.split("#")[0];
              const active = pathname === baseHref || (baseHref !== "/" && pathname.startsWith(`${baseHref}/`));
              return (
                <li key={item.href}>
                  <Link
                    href={item.href}
                    onClick={onNavigate}
                    aria-current={active ? "page" : undefined}
                    className={cn(
                      "flex min-h-10 items-center gap-2.5 rounded-lg px-3 py-2 text-sm font-medium",
                      active
                        ? "bg-forest-500/20 text-white shadow-[inset_3px_0_0_0_var(--color-forest-400)]"
                        : "text-forest-100/85 hover:bg-white/10 hover:text-white",
                    )}
                  >
                    <NavIcon name={item.icon} className="size-4 shrink-0" />
                    <span className="truncate">{item.label}</span>
                    {item.badge === "soon" ? (
                      <span className="ml-auto rounded-full border border-white/25 px-1.5 py-0.5 text-[0.58rem] font-semibold uppercase tracking-wide text-forest-100/85">
                        Soon
                      </span>
                    ) : null}
                  </Link>
                </li>
              );
            })}
          </ul>
        </div>
      ))}
      {user ? (
        <div className="rounded-lg bg-black/15 px-3 py-2.5 text-xs text-forest-100/80">
          <p className="font-semibold text-white">{user.full_name}</p>
          <p>{ROLE_LABELS[user.role] ?? String(user.role).replace(/_/g, " ")}</p>
        </div>
      ) : null}
    </nav>
  );
}

export function MobileDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  if (!open) return null;
  return (
    <div className="fixed inset-0 z-40 lg:hidden">
      <button type="button" aria-label="Close navigation" className="absolute inset-0 bg-forest-900/50" onClick={onClose} />
      <div className="field-texture relative z-10 h-full w-[85%] max-w-xs overflow-y-auto">
        <div className="flex items-center justify-between border-b border-white/15 px-4 py-3">
          <Logo />
          <button
            type="button"
            onClick={onClose}
            aria-label="Close navigation"
            className="rounded-lg p-2 text-forest-100 hover:bg-white/10"
          >
            <X className="size-5" aria-hidden="true" />
          </button>
        </div>
        <SidebarNav onNavigate={onClose} mobile />
      </div>
    </div>
  );
}
