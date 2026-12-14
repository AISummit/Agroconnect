import Link from "next/link";
import Image from "next/image";
import { MapPin, Sprout, Weight } from "lucide-react";
import { Badge, DemoBadge, StatusBadge } from "@/components/ui/badge";
import { formatNaira, formatQuantity } from "@/lib/utils";
import type { Listing } from "@/lib/api/types";

function ListingArtwork({ cropName }: { cropName: string }) {
  const initial = cropName.slice(0, 1).toUpperCase();
  return (
    <div className="relative flex h-36 items-center justify-center overflow-hidden bg-forest-50" aria-hidden="true">
      <div className="absolute inset-0 opacity-70 [background-image:repeating-linear-gradient(115deg,rgba(20,83,45,0.10)_0_2px,transparent_2px_18px)]" />
      <span className="relative font-display text-5xl font-semibold text-forest-600/80">{initial}</span>
    </div>
  );
}

export function ListingCard({ listing }: { listing: Listing }) {
  const photo = listing.primary_photo_url || listing.photos?.[0];
  return (
    <article className="group flex h-full flex-col overflow-hidden rounded-xl border border-line bg-surface-elevated card-shadow">
      <Link href={`/marketplace/${listing.id}`} className="block focus-visible:outline-3">
        {photo ? (
          <div className="relative h-36 w-full overflow-hidden bg-surface-sunken">
            <Image
              src={photo}
              alt={`${listing.crop_name} listing ${listing.reference}`}
              fill
              sizes="(max-width: 640px) 100vw, 320px"
              className="object-cover transition-transform duration-300 group-hover:scale-105"
              loading="lazy"
              unoptimized
            />
          </div>
        ) : (
          <ListingArtwork cropName={listing.crop_name} />
        )}
      </Link>
      <div className="flex flex-1 flex-col gap-2 p-4">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            <Link href={`/marketplace/${listing.id}`} className="focus-visible:outline-3">
              <h3 className="truncate text-base font-semibold text-ink group-hover:underline">
                {listing.crop_name}
                {listing.crop_variety ? <span className="font-normal text-muted"> · {listing.crop_variety}</span> : null}
              </h3>
            </Link>
            <p className="truncate text-xs text-muted">Ref {listing.reference}</p>
          </div>
          <StatusBadge status={listing.status} />
        </div>
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted">
          <span className="inline-flex items-center gap-1">
            <Weight className="size-4" aria-hidden="true" />
            {formatQuantity(listing.quantity, listing.unit)}
          </span>
          {listing.state ? (
            <span className="inline-flex items-center gap-1">
              <MapPin className="size-4" aria-hidden="true" />
              {listing.state}
              {listing.lga ? ` · ${listing.lga}` : ""}
            </span>
          ) : null}
          {listing.distance_km !== null && listing.distance_km !== undefined ? (
            <span>{listing.distance_km.toFixed(0)} km away</span>
          ) : null}
        </div>
        <div className="mt-auto flex flex-wrap items-end justify-between gap-2 pt-1">
          <p className="font-display text-xl font-semibold text-ink">
            {formatNaira(listing.unit_price)}
            {listing.unit ? <span className="text-sm font-sans font-normal text-muted"> / {listing.unit.replace(/_/g, " ")}</span> : null}
          </p>
          <div className="flex flex-wrap gap-1">
            {listing.quality_grade ? (
              <Badge tone="success" icon={<Sprout className="size-3" aria-hidden="true" />}>
                Grade {listing.quality_grade}
              </Badge>
            ) : null}
            {listing.is_demo ? <DemoBadge /> : null}
          </div>
        </div>
      </div>
    </article>
  );
}
