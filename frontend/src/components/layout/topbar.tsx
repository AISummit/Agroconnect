"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Bell, ChevronDown, LogOut, Menu, Plus, Settings, UserRound } from "lucide-react";
import { useAuth } from "@/lib/auth/auth-context";
import { useUnreadCount } from "@/lib/hooks/notifications";
import { DEMO_MODE, ROLE_LABELS, SELLER_ROLES, BUYER_ROLES } from "@/lib/constants";
import { cn, initials } from "@/lib/utils";
import { Logo, MobileDrawer, SidebarNav } from "./sidebar";
import { LowDataToggle } from "./low-data-toggle";

const TITLES: { match: RegExp; title: string }[] = [
  { match: /^\/farmer/, title: "Farmer dashboard" },
  { match: /^\/buyer/, title: "Buyer dashboard" },
  { match: /^\/transporter/, title: "Transporter dashboard" },
  { match: /^\/cooperative/, title: "Cooperative dashboard" },
  { match: /^\/dashboard\/farmer/, title: "Farmer dashboard" },
  { match: /^\/dashboard\/buyer/, title: "Buyer dashboard" },
  { match: /^\/dashboard\/transporter/, title: "Transporter dashboard" },
  { match: /^\/dashboard\/cooperative/, title: "Cooperative dashboard" },
  { match: /^\/dashboard\/admin/, title: "Admin dashboard" },
  { match: /^\/marketplace\/[^/]+/, title: "Listing details" },
  { match: /^\/marketplace/, title: "Marketplace" },
  { match: /^\/listings\/new/, title: "Create a listing" },
  { match: /^\/demand\/new/, title: "New buyer request" },
  { match: /^\/demand\/[^/]+/, title: "Demand details" },
  { match: /^\/demand/, title: "Demand board" },
  { match: /^\/orders\/[^/]+/, title: "Order details" },
  { match: /^\/orders/, title: "Orders" },
  { match: /^\/quotes/, title: "Quotes" },
  { match: /^\/logistics/, title: "Logistics" },
  { match: /^\/market-intelligence/, title: "Market intelligence" },
  { match: /^\/food-loss/, title: "Food loss" },
  { match: /^\/ai\/assistant/, title: "AI assistant" },
  { match: /^\/ai\/command-centre/, title: "AI command centre" },
  { match: /^\/impact/, title: "Impact" },
  { match: /^\/notifications/, title: "Notifications" },
  { match: /^\/settings/, title: "Settings" },
  { match: /^\/admin/, title: "Administration" },
];

export function Topbar({ onOpenMenu }: { onOpenMenu: () => void }) {
  const pathname = usePathname();
  const router = useRouter();
  const { user, status, logout, hasRole } = useAuth();
  const [menuOpen, setMenuOpen] = useState(false);
  const menuRef = useRef<HTMLDivElement>(null);
  const unread = useUnreadCount(status === "authenticated");
  const unreadCount = unread.data?.unread_count ?? unread.data?.unread ?? unread.data?.count ?? 0;

  const title = TITLES.find((t) => t.match.test(pathname))?.title ?? "AGROCONNECT AI";

  useEffect(() => {
    function onClick(e: MouseEvent) {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setMenuOpen(false);
    }
    document.addEventListener("mousedown", onClick);
    return () => document.removeEventListener("mousedown", onClick);
  }, []);

  async function handleLogout() {
    await logout();
    router.push("/login");
  }

  const quickAction = hasRole(...SELLER_ROLES)
    ? { href: "/listings/new", label: "New listing" }
    : hasRole(...BUYER_ROLES)
      ? { href: "/demand/new", label: "New demand" }
      : hasRole("transporter")
        ? { href: "/logistics", label: "Availability" }
        : { href: "/ai/assistant", label: "Ask the assistant" };

  return (
    <header className="sticky top-0 z-30 border-b border-line bg-surface/95 backdrop-blur">
      {DEMO_MODE ? (
        <p className="bg-forest-600 px-4 py-1 text-center text-xs font-semibold tracking-wide text-white">
          Demo environment — seeded demo accounts and labelled demo market data
        </p>
      ) : null}
      <div className="flex min-h-16 items-center gap-3 px-3 sm:px-5">
        <button
          type="button"
          onClick={onOpenMenu}
          className="inline-flex size-11 items-center justify-center rounded-lg border border-line text-ink hover:bg-surface-sunken lg:hidden"
          aria-label="Open navigation menu"
        >
          <Menu className="size-5" aria-hidden="true" />
        </button>
        <div className="min-w-0 flex-1">
          <p className="truncate font-display text-lg font-semibold text-ink">{title}</p>
          <p className="hidden truncate text-xs text-muted sm:block">
            Kwara State · NGN · Coordinated by AGROCONNECT AI
          </p>
        </div>
        <Link
          href={quickAction.href}
          className="hidden min-h-10 items-center gap-1.5 rounded-lg bg-primary px-3 text-sm font-semibold text-primary-ink hover:bg-primary-hover sm:inline-flex"
        >
          <Plus className="size-4" aria-hidden="true" />
          {quickAction.label}
        </Link>
        <Link
          href="/notifications"
          className="relative inline-flex size-11 items-center justify-center rounded-lg border border-line text-ink hover:bg-surface-sunken"
          aria-label={unreadCount > 0 ? `Notifications, ${unreadCount} unread` : "Notifications"}
        >
          <Bell className="size-5" aria-hidden="true" />
          {unreadCount > 0 ? (
            <span className="absolute -right-1 -top-1 flex min-w-5 items-center justify-center rounded-full bg-danger px-1 text-[0.65rem] font-bold text-white">
              {unreadCount > 99 ? "99+" : unreadCount}
            </span>
          ) : null}
        </Link>
        <div className="relative" ref={menuRef}>
          <button
            type="button"
            onClick={() => setMenuOpen((v) => !v)}
            aria-expanded={menuOpen}
            aria-haspopup="menu"
            className="flex min-h-11 items-center gap-2 rounded-lg border border-line px-2 py-1 text-left hover:bg-surface-sunken"
          >
            <span className="flex size-8 items-center justify-center rounded-full bg-forest-100 text-sm font-bold text-forest-800" aria-hidden="true">
              {initials(user?.full_name)}
            </span>
            <span className="hidden max-w-32 truncate text-sm font-semibold text-ink md:block">
              {user?.full_name ?? "Account"}
            </span>
            <ChevronDown className="size-4 text-muted" aria-hidden="true" />
          </button>
          {menuOpen ? (
            <div
              role="menu"
              className="absolute right-0 mt-2 w-60 rounded-xl border border-line bg-surface-elevated py-2 card-shadow"
            >
              <div className="border-b border-line px-3 pb-2">
                <p className="truncate text-sm font-semibold text-ink">{user?.full_name}</p>
                <p className="truncate text-xs text-muted">{user?.email ?? user?.phone}</p>
                <p className={cn("mt-1 inline-flex rounded-full bg-forest-50 px-2 py-0.5 text-xs font-semibold text-forest-800")}>
                  {ROLE_LABELS[user?.role ?? ""] ?? user?.role}
                </p>
              </div>
              <Link href="/settings" role="menuitem" className="flex items-center gap-2 px-3 py-2 text-sm hover:bg-surface-sunken" onClick={() => setMenuOpen(false)}>
                <UserRound className="size-4" aria-hidden="true" /> Profile
              </Link>
              <div className="px-3 py-2">
                <LowDataToggle />
              </div>
              <Link href="/settings#preferences" role="menuitem" className="flex items-center gap-2 px-3 py-2 text-sm hover:bg-surface-sunken" onClick={() => setMenuOpen(false)}>
                <Settings className="size-4" aria-hidden="true" /> Preferences
              </Link>
              <button
                type="button"
                role="menuitem"
                onClick={handleLogout}
                className="flex w-full items-center gap-2 px-3 py-2 text-left text-sm text-danger hover:bg-surface-sunken"
              >
                <LogOut className="size-4" aria-hidden="true" /> Sign out
              </button>
            </div>
          ) : null}
        </div>
      </div>
    </header>
  );
}

export function DashboardShell({ children }: { children: React.ReactNode }) {
  const [drawer, setDrawer] = useState(false);
  return (
    <div className="min-h-screen lg:grid lg:grid-cols-[16rem_1fr]">
      <aside className="field-texture hidden lg:block lg:min-h-screen">
        <div className="sticky top-0 flex max-h-screen flex-col">
          <div className="border-b border-white/15 px-4 py-4">
            <Link href="/" aria-label="AGROCONNECT AI home">
              <Logo />
            </Link>
          </div>
          <div className="flex-1 overflow-y-auto">
            <SidebarNav />
          </div>
        </div>
      </aside>
      <MobileDrawer open={drawer} onClose={() => setDrawer(false)} />
      <div className="flex min-w-0 flex-col">
        <Topbar onOpenMenu={() => setDrawer(true)} />
        <main id="main" className="mx-auto w-full max-w-7xl flex-1 px-3 py-5 sm:px-5 sm:py-7">
          {children}
        </main>
        <footer className="border-t border-line px-4 py-4 text-xs text-muted">
          <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-2">
            <p>AGROCONNECT AI · Kwara State agricultural coordination</p>
            <nav aria-label="Footer" className="flex flex-wrap gap-3">
              <Link href="/impact" className="hover:text-ink">Impact</Link>
              <Link href="/market-intelligence" className="hover:text-ink">Market intelligence</Link>
              <Link href="/settings" className="hover:text-ink">Settings</Link>
            </nav>
          </div>
        </footer>
      </div>
    </div>
  );
}
