import Link from "next/link";
import { ArrowUpRight, Code2, Sparkles } from "lucide-react";

import { NavIcon } from "@/components/layout/nav-icon";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { UPCOMING_FEATURES } from "@/lib/upcoming";

const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000/api/v1";
const DOCS_URL = API_URL.replace(/\/api\/v1\/?$/, "") + "/docs";

export default function ComingSoonPage() {
  const previews = UPCOMING_FEATURES.filter((feature) => feature.status === "preview").length;

  return (
    <div className="mx-auto w-full max-w-5xl space-y-6 px-4 py-6 sm:px-6">
      <header className="space-y-2">
        <p className="flex items-center gap-2 text-xs font-semibold uppercase tracking-[0.18em] text-forest-700">
          <Sparkles className="size-4" aria-hidden="true" /> Roadmap
        </p>
        <h1 className="font-display text-3xl font-semibold text-ink">Coming soon</h1>
        <p className="max-w-3xl text-sm text-muted">
          These modules already work in the API and are being finished in the interface. Every endpoint
          below is live today, so integrators, the mobile app and the demo script can use them while the
          screens land.
        </p>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Badge tone="info">{previews} preview APIs live</Badge>
          <Badge tone="neutral">{UPCOMING_FEATURES.length} on the roadmap</Badge>
          <Link
            href={DOCS_URL}
            target="_blank"
            rel="noreferrer"
            className="inline-flex items-center gap-1 text-sm font-medium text-forest-700 underline-offset-4 hover:underline"
          >
            Open the API reference <ArrowUpRight className="size-4" aria-hidden="true" />
          </Link>
        </div>
      </header>

      <div className="grid gap-4 md:grid-cols-2">
        {UPCOMING_FEATURES.map((feature) => (
          <div key={feature.key} id={feature.key} className="scroll-mt-24">
          <Card className="h-full">
            <CardHeader
              title={
                <span className="flex items-center gap-2">
                  <span className="flex size-8 items-center justify-center rounded-lg bg-forest-500/15 text-forest-700">
                    <NavIcon name={feature.icon} className="size-4" />
                  </span>
                  {feature.title}
                </span>
              }
              description={feature.tagline}
              actions={
                <Badge tone={feature.status === "preview" ? "warning" : "neutral"}>
                  {feature.status === "preview" ? "Preview" : "Planned"}
                </Badge>
              }
            />
            <CardContent className="space-y-3">
              <p className="text-sm text-muted">{feature.description}</p>
              <div className="space-y-1">
                <p className="flex items-center gap-1.5 text-[0.7rem] font-semibold uppercase tracking-wide text-muted">
                  <Code2 className="size-3.5" aria-hidden="true" /> Available now
                </p>
                <ul className="space-y-1">
                  {feature.endpoints.map((endpoint) => (
                    <li key={endpoint}>
                      <code className="block rounded bg-surface-sunken px-2 py-1 font-mono text-[0.72rem] text-ink">
                        {endpoint}
                      </code>
                    </li>
                  ))}
                </ul>
              </div>
            </CardContent>
          </Card>
          </div>
        ))}
      </div>

      <p className="text-xs text-muted">
        Nothing here is a mock: each endpoint returns persisted data, and anything estimated is labelled
        as an estimate. Screens for these modules ship in the next release.
      </p>
    </div>
  );
}
