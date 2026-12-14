/**
 * The analytics dashboard payload is owned by the analytics module and may gain
 * fields. Rather than freeze a schema, we read the shapes it plausibly returns:
 * a list of KPI objects (label/value/unit) or a flat object of numeric metrics.
 * Anything we cannot read is simply not shown — never invented.
 */
import type { DashboardPayload } from "../api/types";
import { formatNaira } from "./format";

export interface DashboardStat {
  label: string;
  value: string;
  hint?: string;
}

const LIST_KEYS = ["kpis", "metrics", "cards", "stats", "widgets", "summary_cards"] as const;

function humanise(key: string): string {
  return key
    .replace(/[_-]+/g, " ")
    .replace(/([a-z])([A-Z])/g, "$1 $2")
    .replace(/\b\w/g, (c) => c.toUpperCase());
}

function formatValue(key: string, raw: unknown): string | null {
  if (typeof raw === "number") {
    if (/amount|revenue|value|gmv|naira|price/.test(key.toLowerCase())) return formatNaira(raw, { compact: true });
    return raw.toLocaleString("en-NG");
  }
  if (typeof raw === "string" && raw.trim() !== "") return raw;
  return null;
}

function fromEntry(entry: Record<string, unknown>): DashboardStat | null {
  const label = [entry.label, entry.name, entry.title, entry.metric, entry.key].find(
    (candidate): candidate is string => typeof candidate === "string" && candidate.trim() !== "",
  );
  if (!label) return null;
  const rawValue =
    entry.value ?? entry.count ?? entry.total ?? (typeof entry.value === "object" && entry.value !== null
      ? (entry.value as Record<string, unknown>).value
      : undefined);
  const value = formatValue(label, rawValue);
  if (value === null) return null;
  const unit = typeof entry.unit === "string" ? entry.unit : undefined;
  const hint = typeof entry.calculation === "string" ? entry.calculation : typeof entry.source === "string" ? entry.source : undefined;
  return { label: humanise(label), value: unit ? `${value} ${unit}` : value, hint };
}

export function normalizeDashboard(payload: DashboardPayload | null): DashboardStat[] {
  if (!payload) return [];

  for (const key of LIST_KEYS) {
    const candidate = payload[key];
    if (Array.isArray(candidate)) {
      const stats = candidate
        .filter((item): item is Record<string, unknown> => typeof item === "object" && item !== null)
        .map(fromEntry)
        .filter((stat): stat is DashboardStat => stat !== null);
      if (stats.length) return stats.slice(0, 8);
    }
  }

  const stats: DashboardStat[] = [];
  for (const [key, value] of Object.entries(payload)) {
    if (["role", "is_demo", "generated_at", "period", "user_id", "currency"].includes(key)) continue;
    if (typeof value === "number" || typeof value === "string") {
      const formatted = formatValue(key, value);
      if (formatted) stats.push({ label: humanise(key), value: formatted });
    } else if (typeof value === "object" && value !== null) {
      const stat = fromEntry({ ...(value as Record<string, unknown>), key });
      if (stat) stats.push(stat);
    }
    if (stats.length >= 8) break;
  }
  return stats;
}
