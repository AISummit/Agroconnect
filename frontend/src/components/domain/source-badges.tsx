import { Badge } from "@/components/ui/badge";
import { formatPercent, relativeTime } from "@/lib/utils";

export function ProvenanceBadges({
  source,
  observedAt,
  confidence,
  isDemo,
  stale,
}: {
  source?: string | null;
  observedAt?: string | null;
  confidence?: number | null;
  isDemo?: boolean;
  stale?: boolean;
}) {
  return (
    <span className="flex flex-wrap items-center gap-1.5">
      {source ? <Badge tone="outline">{source}</Badge> : <Badge tone="outline">Source not stated</Badge>}
      {observedAt ? <Badge tone="neutral">Observed {relativeTime(observedAt)}</Badge> : null}
      {typeof confidence === "number" ? (
        <Badge tone={confidence >= 0.75 ? "success" : confidence >= 0.5 ? "warning" : "danger"}>
          Confidence {formatPercent(confidence)}
        </Badge>
      ) : null}
      {isDemo ? <Badge tone="outline" className="border-dashed">Demo data</Badge> : null}
      {stale ? <Badge tone="warning">Stale</Badge> : null}
    </span>
  );
}
