import type { Page, PageMeta } from "./types";

/** List endpoints return `{items, meta}`; detail helpers sometimes return bare arrays. */
export function itemsOf<T>(data: Page<T> | T[] | null | undefined): T[] {
  if (!data) return [];
  if (Array.isArray(data)) return data;
  return Array.isArray(data.items) ? data.items : [];
}

export function metaOf<T>(data: Page<T> | T[] | null | undefined): PageMeta | null {
  if (!data || Array.isArray(data)) return null;
  return data.meta ?? null;
}
