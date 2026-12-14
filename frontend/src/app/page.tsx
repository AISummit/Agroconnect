"use client";

import Link from "next/link";
import {
  ArrowRight,
  BadgeCheck,
  BarChart3,
  Bot,
  CheckCircle2,
  ClipboardList,
  Leaf,
  MapPin,
  Package,
  ShieldCheck,
  Sprout,
  Truck,
  Users,
  Wallet,
} from "lucide-react";
import { Logo } from "@/components/layout/sidebar";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
import { useImpact } from "@/lib/hooks/analytics";
import { ApiError } from "@/lib/api/client";
import { useAuth } from "@/lib/auth/auth-context";
import { DEMO_MODE } from "@/lib/constants";
import { formatNumber } from "@/lib/utils";
import type { ImpactMetric, ImpactSummary } from "@/lib/api/types";

const ILLUSTRATIVE_STATS = [
  { label: "Farmers connected", value: 1_250, unit: "farmers", note: "Illustrative target" },
  { label: "Produce coordinated", value: 480_000, unit: "kg", note: "Illustrative target" },
  { label: "Post-harvest loss avoided", value: 62_000, unit: "kg", note: "Illustrative target" },
  { label: "Avg. time to match", value: 26, unit: "minutes", note: "Illustrative target" },
];

function metricsOf(data: ImpactSummary | undefined): ImpactMetric[] {
  if (!data) return [];
  if (Array.isArray(data.metrics)) return data.metrics;
  if (Array.isArray(data.records)) return data.records;
  return [];
}

function ImpactBand() {
  const impact = useImpact();
  const { status } = useAuth();
  const metrics = metricsOf(impact.data).slice(0, 4);
  const live = !impact.isError && metrics.length > 0;
  const restricted = impact.error instanceof ApiError && (impact.error.status === 401 || impact.error.status === 403);
  const reason = restricted
    ? status === "authenticated"
      ? "Live impact needs an account with analytics access (cooperative manager, admin or support). Figures below are illustrative targets."
      : "Live impact figures are account-scoped. Sign in with a demo cooperative, admin or support account to see them; the figures below are illustrative targets."
    : "The impact endpoint could not be reached, so these figures are illustrative targets, not live measurements.";
  const displayStats = live
    ? metrics.map((metric, index) => ({
        label: metric.label ?? metric.kind ?? metric.metric ?? `Metric ${index + 1}`,
        value: metric.value,
        unit: metric.unit ?? undefined,
        note:
          [metric.source, metric.period].filter(Boolean).join(" · ") ||
          (metric.is_estimate ? "Estimate" : "Measured"),
      }))
    : ILLUSTRATIVE_STATS;

  return (
    <section id="impact" aria-labelledby="impact-heading" className="border-y border-line bg-surface-elevated">
      <div className="mx-auto max-w-6xl px-4 py-12 sm:px-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.22em] text-forest-600">Measured impact</p>
            <h2 id="impact-heading" className="mt-1 font-display text-2xl font-semibold sm:text-3xl">
              Numbers with a provenance trail
            </h2>
            <p className="mt-1 max-w-2xl text-sm text-muted">
              Every metric on the impact page carries its value, unit, calculation, source, period and whether it is
              measured or estimated.
            </p>
          </div>
          {live ? (
            <Badge tone="success" icon={<CheckCircle2 className="size-3" aria-hidden="true" />}>
              Live from /analytics/impact
            </Badge>
          ) : (
            <Badge tone="warning">Illustrative — {restricted ? "sign-in required" : "API not reachable"}</Badge>
          )}
        </div>

        {impact.isLoading ? (
          <div className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {Array.from({ length: 4 }).map((_, i) => (
              <Skeleton key={i} className="h-28" />
            ))}
          </div>
        ) : (
          <dl className="mt-6 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
            {displayStats.map((stat, index) => (
              <div key={`${stat.label}-${index}`} className="rounded-xl border border-line bg-surface p-4">
                <dt className="text-sm font-semibold text-muted">{stat.label}</dt>
                <dd className="mt-1 font-display text-3xl font-semibold text-ink">
                  {formatNumber(stat.value, 0)}
                  {stat.unit ? <span className="ml-1 font-sans text-sm font-medium text-muted">{stat.unit}</span> : null}
                </dd>
                <p className="mt-2 text-xs text-muted">{stat.note}</p>
              </div>
            ))}
          </dl>
        )}
        <p className="mt-4 text-xs text-muted">
          {live
            ? "Figures above come from the platform analytics endpoint and are labelled measured or estimated per record."
            : reason}{" "}
          <Link href="/impact" className="font-semibold text-primary underline">
            See the full impact ledger
          </Link>
        </p>
      </div>
    </section>
  );
}

const STEPS = [
  {
    icon: ClipboardList,
    title: "List or request",
    body: "A farmer lists available produce in four steps, by voice or by typing. A buyer posts what they need, with grade, quantity and deadline.",
  },
  {
    icon: Bot,
    title: "The agents match",
    body: "Matching, market, logistics and food-loss agents score the pair on distance, grade, price and perishability — with an explainable breakdown.",
  },
  {
    icon: Wallet,
    title: "Quote and pay",
    body: "Quotes are negotiated in one place. Orders reserve inventory atomically and payments run through a verified provider callback.",
  },
  {
    icon: Truck,
    title: "Move and confirm",
    body: "A transporter is assigned from confirmed availability, the buyer tracks delivery, and a verified rescue is recorded after confirmation.",
  },
];

const BENEFICIARIES = [
  {
    icon: Sprout,
    title: "Farmers",
    items: ["Sell before harvest peaks", "See a fair price range", "Voice listings in Yoruba, Hausa or Igbo"],
  },
  {
    icon: Package,
    title: "Buyers",
    items: ["Matched supply by grade and distance", "Quote history you can audit", "Delivery tracking and receipts"],
  },
  {
    icon: Truck,
    title: "Transporters",
    items: ["Declare real availability windows", "Consolidated trips", "Proof of delivery"],
  },
  {
    icon: Users,
    title: "Cooperatives",
    items: ["Aggregate member supply", "Bulk demand visibility", "Reliability and verification records"],
  },
];

export default function LandingPage() {
  return (
    <div className="min-h-screen">
      {DEMO_MODE ? (
        <p className="bg-forest-600 px-4 py-1.5 text-center text-xs font-semibold tracking-wide text-white">
          Demo mode — seeded demo accounts and clearly labelled demo market data
        </p>
      ) : null}
      <header className="sticky top-0 z-30 border-b border-line bg-surface/95 backdrop-blur">
        <div className="mx-auto flex min-h-16 max-w-6xl items-center justify-between gap-3 px-4 sm:px-6">
          <Link href="/" aria-label="AGROCONNECT AI home" className="flex items-center gap-2">
            <span className="flex size-9 items-center justify-center rounded-lg bg-primary text-primary-ink" aria-hidden="true">
              <Sprout className="size-5" />
            </span>
            <span className="leading-tight">
              <span className="block font-display text-base font-semibold tracking-wide text-ink">AGROCONNECT</span>
              <span className="block text-[0.65rem] font-semibold uppercase tracking-[0.2em] text-forest-600">AI</span>
            </span>
          </Link>
          <nav aria-label="Landing navigation" className="hidden items-center gap-5 text-sm font-medium text-ink md:flex">
            <a href="#problem" className="hover:text-primary">The problem</a>
            <a href="#how" className="hover:text-primary">How it works</a>
            <a href="#beneficiaries" className="hover:text-primary">Who benefits</a>
            <a href="#impact" className="hover:text-primary">Impact</a>
            <Link href="/marketplace" className="hover:text-primary">Marketplace</Link>
          </nav>
          <div className="flex items-center gap-2">
            <Link href="/login" className="inline-flex min-h-10 items-center rounded-lg border-2 border-primary/30 px-3 text-sm font-semibold text-primary hover:border-primary">
              Sign in
            </Link>
            <Link href="/register" className="inline-flex min-h-10 items-center gap-1 rounded-lg bg-primary px-3 text-sm font-semibold text-primary-ink hover:bg-primary-hover">
              Get started
              <ArrowRight className="size-4" aria-hidden="true" />
            </Link>
          </div>
        </div>
      </header>

      <main id="main">
        <section className="field-texture relative overflow-hidden text-white">
          <div className="mx-auto grid max-w-6xl gap-8 px-4 py-14 sm:px-6 sm:py-20 lg:grid-cols-[1.15fr_0.85fr] lg:items-center">
            <div>
              <p className="inline-flex items-center gap-2 rounded-full border border-white/25 bg-white/10 px-3 py-1 text-xs font-semibold uppercase tracking-[0.18em]">
                <MapPin className="size-3.5" aria-hidden="true" />
                Kwara State · Nigeria
              </p>
              <h1 className="mt-4 font-display text-4xl font-semibold leading-[1.08] sm:text-5xl lg:text-6xl">
                From farm to market,
                <span className="block text-forest-200">without the waste.</span>
              </h1>
              <p className="mt-4 font-display text-lg font-medium text-forest-100 sm:text-xl">
                Reducing food waste. Connecting farmers. Feeding communities.
              </p>
              <p className="mt-4 max-w-xl text-base text-forest-50/90 sm:text-lg">
                Tomatoes, pepper, onion, maize and more move from Kwara farms to real buyers with matching,
                market prices, logistics and AI coordination in one place — so less harvest rots and more income
                reaches the farm gate.
              </p>
              <div className="mt-7 flex flex-wrap gap-3">
                <Link href="/register" className="inline-flex min-h-12 items-center gap-2 rounded-lg bg-white px-5 font-semibold text-forest-800 hover:bg-forest-50">
                  Create an account
                  <ArrowRight className="size-4" aria-hidden="true" />
                </Link>
                <Link href="/marketplace" className="inline-flex min-h-12 items-center gap-2 rounded-lg border-2 border-white/40 px-5 font-semibold text-white hover:bg-white/10">
                  Browse the marketplace
                </Link>
              </div>
              <ul className="mt-6 flex flex-wrap gap-x-5 gap-y-2 text-sm text-forest-50/90">
                <li className="inline-flex items-center gap-1.5"><ShieldCheck className="size-4" aria-hidden="true" /> Verified accounts</li>
                <li className="inline-flex items-center gap-1.5"><BadgeCheck className="size-4" aria-hidden="true" /> Explainable matches</li>
                <li className="inline-flex items-center gap-1.5"><Leaf className="size-4" aria-hidden="true" /> Verified rescue only after delivery</li>
              </ul>
            </div>
            <div className="grid gap-3 sm:grid-cols-2">
              {[
                { title: "Supply", body: "Amina has 200 crates of tomato ready in Asa LGA.", icon: Sprout },
                { title: "Demand", body: "A wholesaler in Ilorin needs 100 crates by Friday.", icon: Package },
                { title: "Match", body: "94% fit — 18 km, grade B+, price inside budget.", icon: Bot },
                { title: "Movement", body: "Refrigerated pickup assigned; buyer confirms delivery.", icon: Truck },
              ].map((card) => (
                <div key={card.title} className="rounded-xl border border-white/20 bg-forest-900/35 p-4 backdrop-blur-sm">
                  <card.icon className="size-5 text-forest-200" aria-hidden="true" />
                  <p className="mt-2 text-sm font-semibold uppercase tracking-wide text-forest-100">{card.title}</p>
                  <p className="mt-1 text-sm text-white/90">{card.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section id="problem" aria-labelledby="problem-heading" className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
          <div className="grid gap-8 lg:grid-cols-[0.9fr_1.1fr]">
            <div>
              <p className="text-xs font-bold uppercase tracking-[0.22em] text-clay-600">The problem</p>
              <h2 id="problem-heading" className="mt-1 font-display text-3xl font-semibold sm:text-4xl">
                Good food, lost in the gap between farm and buyer.
              </h2>
            </div>
            <div className="space-y-4 text-base text-ink">
              <p>
                A smallholder harvests at the same time as their neighbours. Buyers are in another LGA. Prices are
                guessed, transport is improvised, and perishable produce waits in the heat while everyone looks for a
                better deal.
              </p>
              <p>
                The result is predictable: glut at harvest, spoilage in transit, and farmers accepting whatever the
                first buyer offers. Buyers overpay for inconsistent grade. Nobody can prove what was saved.
              </p>
              <div className="grid gap-3 sm:grid-cols-3">
                {[
                  { title: "Fragmented supply", body: "Small volumes, scattered and hard to find." },
                  { title: "Opaque prices", body: "No shared reference for grade and market price." },
                  { title: "Unplanned movement", body: "Transport booked after the produce is already ripe." },
                ].map((item) => (
                  <div key={item.title} className="rounded-lg border border-line bg-surface-elevated p-3">
                    <p className="text-sm font-semibold text-ink">{item.title}</p>
                    <p className="mt-1 text-sm text-muted">{item.body}</p>
                  </div>
                ))}
              </div>
            </div>
          </div>
        </section>

        <section aria-labelledby="solution-heading" className="bg-forest-50/70">
          <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
            <p className="text-xs font-bold uppercase tracking-[0.22em] text-forest-600">The solution</p>
            <h2 id="solution-heading" className="mt-1 max-w-3xl font-display text-3xl font-semibold sm:text-4xl">
              One coordination layer for supply, demand, price, transport and proof.
            </h2>
            <div className="mt-7 grid gap-4 md:grid-cols-3">
              {[
                {
                  icon: Bot,
                  title: "Multi-agent coordination",
                  body: "A LangGraph orchestrator plans the work; specialist agents handle matching, market intelligence, logistics, quality and food loss — with human approval before irreversible actions.",
                },
                {
                  icon: BarChart3,
                  title: "Market intelligence you can audit",
                  body: "Every price carries its source, observation time and confidence. Stale and demo observations are labelled, never blended silently into a recommendation.",
                },
                {
                  icon: Leaf,
                  title: "Food loss, measured honestly",
                  body: "Urgency is ranked by perishability and remaining usable hours. A rescue only counts as verified after delivery confirmation.",
                },
              ].map((card) => (
                <article key={card.title} className="rounded-xl border border-line bg-surface-elevated p-5 card-shadow">
                  <card.icon className="size-6 text-primary" aria-hidden="true" />
                  <h3 className="mt-3 font-display text-xl font-semibold">{card.title}</h3>
                  <p className="mt-2 text-sm text-muted">{card.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section id="how" aria-labelledby="how-heading" className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
          <p className="text-xs font-bold uppercase tracking-[0.22em] text-clay-600">How it works</p>
          <h2 id="how-heading" className="mt-1 font-display text-3xl font-semibold sm:text-4xl">
            Four steps, one shared record.
          </h2>
          <ol className="mt-7 grid gap-4 md:grid-cols-2 lg:grid-cols-4">
            {STEPS.map((step, index) => (
              <li key={step.title} className="rounded-xl border border-line bg-surface-elevated p-5">
                <div className="flex items-center justify-between">
                  <step.icon className="size-6 text-primary" aria-hidden="true" />
                  <span className="font-display text-3xl font-semibold text-forest-200">{index + 1}</span>
                </div>
                <h3 className="mt-3 text-base font-semibold text-ink">{step.title}</h3>
                <p className="mt-1 text-sm text-muted">{step.body}</p>
              </li>
            ))}
          </ol>
        </section>

        <section id="beneficiaries" aria-labelledby="beneficiaries-heading" className="bg-surface-elevated">
          <div className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
            <p className="text-xs font-bold uppercase tracking-[0.22em] text-forest-600">Who benefits</p>
            <h2 id="beneficiaries-heading" className="mt-1 font-display text-3xl font-semibold sm:text-4xl">
              Built for the whole chain, not just the buyer.
            </h2>
            <div className="mt-7 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              {BENEFICIARIES.map((group) => (
                <div key={group.title} className="rounded-xl border border-line bg-surface p-5">
                  <group.icon className="size-6 text-primary" aria-hidden="true" />
                  <h3 className="mt-2 text-base font-semibold text-ink">{group.title}</h3>
                  <ul className="mt-2 space-y-1.5 text-sm text-muted">
                    {group.items.map((item) => (
                      <li key={item} className="flex gap-2">
                        <CheckCircle2 className="mt-0.5 size-4 shrink-0 text-forest-500" aria-hidden="true" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
            </div>
          </div>
        </section>

        <ImpactBand />

        <section className="mx-auto max-w-6xl px-4 py-14 sm:px-6">
          <div className="rounded-2xl border border-forest-200 bg-forest-50 p-6 sm:p-10">
            <div className="flex flex-wrap items-center justify-between gap-5">
              <div className="max-w-xl">
                <h2 className="font-display text-2xl font-semibold sm:text-3xl">Start with a real listing or a real request.</h2>
                <p className="mt-2 text-sm text-muted sm:text-base">
                  Create a free account, or sign in with one of the seeded demo accounts to explore each role with
                  clearly labelled demo data.
                </p>
              </div>
              <div className="flex flex-wrap gap-3">
                <Link href="/register" className="inline-flex min-h-12 items-center gap-2 rounded-lg bg-primary px-5 font-semibold text-primary-ink hover:bg-primary-hover">
                  Create an account
                  <ArrowRight className="size-4" aria-hidden="true" />
                </Link>
                <Link href="/login" className="inline-flex min-h-12 items-center rounded-lg border-2 border-primary/40 px-5 font-semibold text-primary hover:border-primary">
                  Use a demo account
                </Link>
              </div>
            </div>
          </div>
        </section>
      </main>

      <footer className="border-t border-line bg-surface-elevated">
        <div className="mx-auto flex max-w-6xl flex-wrap items-start justify-between gap-6 px-4 py-8 sm:px-6">
          <div>
            <Logo />
            <p className="mt-2 max-w-sm text-sm text-muted">
              AI-powered agricultural supply-chain coordination for Kwara State, Nigeria. Reducing food waste,
              connecting farmers, feeding communities.
            </p>
          </div>
          <nav aria-label="Footer navigation" className="grid grid-cols-2 gap-x-10 gap-y-2 text-sm sm:grid-cols-3">
            <Link href="/marketplace" className="text-muted hover:text-ink">Marketplace</Link>
            <Link href="/demand" className="text-muted hover:text-ink">Demand board</Link>
            <Link href="/market-intelligence" className="text-muted hover:text-ink">Market intelligence</Link>
            <Link href="/food-loss" className="text-muted hover:text-ink">Food loss</Link>
            <Link href="/impact" className="text-muted hover:text-ink">Impact</Link>
            <Link href="/login" className="text-muted hover:text-ink">Sign in</Link>
            <Link href="/register" className="text-muted hover:text-ink">Register</Link>
            <Link href="/forgot-password" className="text-muted hover:text-ink">Forgot password</Link>
          </nav>
        </div>
        <div className="border-t border-line px-4 py-3 text-center text-xs text-muted">
          © {new Date().getFullYear()} AGROCONNECT AI · Demo data is labelled wherever it appears.
        </div>
      </footer>
    </div>
  );
}
