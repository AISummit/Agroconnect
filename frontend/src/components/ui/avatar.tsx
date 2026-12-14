import Image from "next/image";
import { cn, initials } from "@/lib/utils";

export type AvatarSize = "xs" | "sm" | "md" | "lg";

const sizes: Record<AvatarSize, { box: string; text: string; px: number }> = {
  xs: { box: "size-6", text: "text-[0.6rem]", px: 24 },
  sm: { box: "size-8", text: "text-xs", px: 32 },
  md: { box: "size-10", text: "text-sm", px: 40 },
  lg: { box: "size-14", text: "text-lg", px: 56 },
};

/**
 * User/business avatar. Falls back to deterministic initials when there is no
 * image, so the layout never depends on an uploaded file existing.
 */
export function Avatar({
  name,
  src,
  size = "md",
  className,
  tone = "primary",
}: {
  name?: string | null;
  src?: string | null;
  size?: AvatarSize;
  className?: string;
  tone?: "primary" | "neutral";
}) {
  const label = name?.trim() || "Account";
  const initialsText = initials(label);
  const spec = sizes[size];
  return (
    <span
      className={cn(
        "relative inline-flex shrink-0 items-center justify-center overflow-hidden rounded-full font-bold",
        spec.box,
        tone === "primary" ? "bg-forest-100 text-forest-800" : "bg-surface-sunken text-ink",
        className,
      )}
    >
      {src ? (
        <Image src={src} alt={`${label} avatar`} width={spec.px} height={spec.px} className="size-full object-cover" unoptimized />
      ) : (
        <span className={cn(spec.text)} aria-hidden="true">
          {initialsText}
        </span>
      )}
      <span className="sr-only">{label}</span>
    </span>
  );
}
