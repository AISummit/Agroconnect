import { Check, Circle, Truck } from "lucide-react";
import { formatDateTime, titleCase } from "@/lib/utils";
import type { OrderTimelineEvent } from "@/lib/api/types";

export function OrderTimeline({ events }: { events: OrderTimelineEvent[] }) {
  if (events.length === 0) {
    return <p className="text-sm text-muted">No timeline events recorded yet.</p>;
  }
  return (
    <ol className="relative space-y-4 border-l-2 border-line pl-5">
      {events.map((event, index) => {
        const at = event.at ?? event.created_at;
        const isLast = index === events.length - 1;
        return (
          <li key={event.id ?? `${event.status ?? event.type ?? "event"}-${index}`} className="relative">
            <span
              className="absolute -left-[1.7rem] flex size-5 items-center justify-center rounded-full border-2 border-line bg-surface-elevated"
              aria-hidden="true"
            >
              {isLast ? <Truck className="size-3 text-primary" /> : <Check className="size-3 text-forest-600" />}
            </span>
            <p className="text-sm font-semibold text-ink">
              {event.label ?? titleCase(event.status ?? event.type ?? "Event")}
            </p>
            <p className="text-xs text-muted">
              {formatDateTime(at)}
              {event.actor ? ` · ${event.actor}` : ""}
            </p>
            {event.description ? <p className="mt-1 text-sm text-muted">{event.description}</p> : null}
          </li>
        );
      })}
    </ol>
  );
}

export function EmptyTimeline() {
  return (
    <p className="inline-flex items-center gap-2 text-sm text-muted">
      <Circle className="size-3" aria-hidden="true" /> Timeline will appear once the order moves.
    </p>
  );
}
