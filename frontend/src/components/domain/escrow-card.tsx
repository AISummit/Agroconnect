"use client";

import { ShieldCheck } from "lucide-react";

import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { useApiQuery } from "@/lib/hooks/helpers";
import { formatDateTime, formatNaira } from "@/lib/utils";

interface EscrowView {
  id: string;
  reference: string;
  status: "pending" | "held" | "released" | "disputed" | "refunded";
  amount: number;
  currency: string;
  held_at?: string | null;
  released_at?: string | null;
  refunded_at?: string | null;
  release_basis?: string | null;
  next_step?: string;
  goods?: { held: boolean; quantity_kg: number };
}

const TONES: Record<string, "neutral" | "success" | "warning" | "danger" | "info"> = {
  pending: "neutral",
  held: "warning",
  disputed: "danger",
  released: "success",
  refunded: "info",
};

const LABELS: Record<string, string> = {
  pending: "Awaiting payment",
  held: "Funds held",
  disputed: "Frozen (dispute)",
  released: "Released to farmer",
  refunded: "Refunded to buyer",
};

/** Escrow panel for the order detail page: buyer funds held until delivery is confirmed. */
export function EscrowCard({ orderId }: { orderId: string }) {
  const query = useApiQuery<EscrowView>(["escrow", "order", orderId], `/escrow/order/${orderId}`, {
    retry: 0,
    staleTime: 10_000,
  });
  const escrow = query.data;
  if (query.isError || !escrow) return null;

  return (
    <Card>
      <CardHeader
        title={
          <span className="flex items-center gap-2">
            <ShieldCheck className="size-4 text-forest-700" aria-hidden="true" /> Escrow
          </span>
        }
        description="Buyer funds are held and released only after delivery is confirmed. Goods stay reserved for the order."
        actions={<Badge tone={TONES[escrow.status] ?? "neutral"}>{LABELS[escrow.status] ?? escrow.status}</Badge>}
      />
      <CardContent>
        <dl className="grid gap-4 sm:grid-cols-4">
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted">Amount held</dt>
            <dd className="font-semibold">{formatNaira(escrow.amount)}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted">Goods</dt>
            <dd className="font-semibold">
              {escrow.goods?.held ? `Reserved · ${escrow.goods.quantity_kg.toLocaleString()} kg` : "Released"}
            </dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted">Held since</dt>
            <dd className="font-semibold">{escrow.held_at ? formatDateTime(escrow.held_at) : "—"}</dd>
          </div>
          <div>
            <dt className="text-xs uppercase tracking-wide text-muted">Reference</dt>
            <dd className="font-mono text-xs">{escrow.reference}</dd>
          </div>
        </dl>
        {escrow.next_step ? <p className="mt-3 text-sm text-muted">{escrow.next_step}</p> : null}
        {escrow.released_at ? (
          <p className="mt-1 text-xs text-muted">
            Released {formatDateTime(escrow.released_at)} · basis: {escrow.release_basis ?? "—"}
          </p>
        ) : null}
        {escrow.refunded_at ? <p className="mt-1 text-xs text-muted">Refunded {formatDateTime(escrow.refunded_at)}</p> : null}
      </CardContent>
    </Card>
  );
}
