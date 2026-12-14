import Link from "next/link";
import { CalendarClock, MapPin, Weight } from "lucide-react";
import { StatusBadge } from "@/components/ui/badge";
import { formatDate, formatNaira, formatQuantity } from "@/lib/utils";
import type { Demand } from "@/lib/api/types";

export function DemandCard({ demand }: { demand: Demand }) {
  return (
    <article className="rounded-xl border border-line bg-surface-elevated p-4 card-shadow">
      <div className="flex flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <Link href={`/demand/${demand.id}`} className="hover:underline">
            <h3 className="text-base font-semibold text-ink">{demand.crop_name}</h3>
          </Link>
          <p className="text-xs text-muted">Ref {demand.reference}</p>
        </div>
        <StatusBadge status={demand.status} />
      </div>
      <dl className="mt-3 grid grid-cols-2 gap-2 text-sm">
        <div>
          <dt className="text-xs uppercase tracking-wide text-muted">Quantity</dt>
          <dd className="inline-flex items-center gap-1 font-medium text-ink">
            <Weight className="size-3.5 text-muted" aria-hidden="true" />
            {formatQuantity(demand.quantity, demand.unit)}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wide text-muted">Max price</dt>
          <dd className="font-medium text-ink">
            {formatNaira(demand.max_unit_price)}
            {demand.unit ? <span className="text-muted"> / {demand.unit.replace(/_/g, " ")}</span> : null}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wide text-muted">Location</dt>
          <dd className="inline-flex items-center gap-1 font-medium text-ink">
            <MapPin className="size-3.5 text-muted" aria-hidden="true" />
            {demand.state ?? "—"}
            {demand.lga ? ` · ${demand.lga}` : ""}
          </dd>
        </div>
        <div>
          <dt className="text-xs uppercase tracking-wide text-muted">Required by</dt>
          <dd className="inline-flex items-center gap-1 font-medium text-ink">
            <CalendarClock className="size-3.5 text-muted" aria-hidden="true" />
            {formatDate(demand.required_by)}
          </dd>
        </div>
      </dl>
      {demand.quality_grade_min ? (
        <p className="mt-2 text-xs text-muted">Minimum grade {demand.quality_grade_min}</p>
      ) : null}
      <Link
        href={`/demand/${demand.id}`}
        className="mt-3 inline-block text-sm font-semibold text-primary underline-offset-2 hover:underline"
      >
        View matches and quotes
      </Link>
    </article>
  );
}
