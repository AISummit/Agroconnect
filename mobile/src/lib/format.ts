/** Formatting helpers shared by every screen. */

export function formatNaira(amount: number | null | undefined, opts: { compact?: boolean } = {}): string {
  if (amount === null || amount === undefined || Number.isNaN(amount)) return "—";
  if (opts.compact && Math.abs(amount) >= 1_000_000) {
    return `₦${(amount / 1_000_000).toFixed(1)}M`;
  }
  if (opts.compact && Math.abs(amount) >= 10_000) {
    return `₦${Math.round(amount / 1000)}k`;
  }
  return `₦${Math.round(amount).toLocaleString("en-NG")}`;
}

export function formatQuantity(value: number | null | undefined, unit: string | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const rounded = Math.round(value * 100) / 100;
  return `${rounded.toLocaleString("en-NG")} ${unit ?? ""}`.trim();
}

/** Locale-stable date: "12 Mar 2026". Accepts ISO strings and date-only strings. */
export function formatDate(value: string | null | undefined): string {
  if (!value) return "—";
  const date = new Date(value.length <= 10 ? `${value}T00:00:00Z` : value);
  if (Number.isNaN(date.getTime())) return value;
  const months = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const month = months[date.getUTCMonth()] ?? "";
  return `${date.getUTCDate()} ${month} ${date.getUTCFullYear()}`;
}

export function formatRelative(value: string | null | undefined, now = new Date()): string {
  if (!value) return "—";
  const date = new Date(value.length <= 10 ? `${value}T00:00:00Z` : value);
  if (Number.isNaN(date.getTime())) return value;
  const diffMs = now.getTime() - date.getTime();
  const minutes = Math.round(diffMs / 60000);
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `${hours} h ago`;
  const days = Math.round(hours / 24);
  if (days < 30) return `${days} d ago`;
  return formatDate(value);
}

export function titleCase(value: string | null | undefined): string {
  if (!value) return "—";
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

export function statusTone(status: string | null | undefined): "success" | "warning" | "danger" | "neutral" | "info" {
  switch ((status ?? "").toLowerCase()) {
    case "active":
    case "confirmed":
    case "approved":
    case "delivered":
    case "paid":
    case "completed":
    case "verified":
      return "success";
    case "draft":
    case "pending":
    case "awaiting_approval":
    case "in_review":
    case "processing":
      return "warning";
    case "rejected":
    case "cancelled":
    case "failed":
      return "danger";
    case "expired":
    case "sold":
      return "neutral";
    default:
      return "info";
  }
}
