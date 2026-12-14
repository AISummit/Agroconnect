"use client";

import { useId, useRef } from "react";
import { cn } from "@/lib/utils";

export interface TabItem {
  id: string;
  label: string;
  badge?: React.ReactNode;
  content: React.ReactNode;
}

export function Tabs({
  items,
  value,
  onChange,
  label,
}: {
  items: TabItem[];
  value?: string;
  onChange?: (id: string) => void;
  label: string;
}) {
  const baseId = useId();
  const listRef = useRef<HTMLDivElement>(null);
  const active = value ?? items[0]?.id;
  const activeItem = items.find((item) => item.id === active) ?? items[0];

  function handleKeyDown(e: React.KeyboardEvent) {
    const idx = items.findIndex((i) => i.id === active);
    if (e.key === "ArrowRight" || e.key === "ArrowLeft") {
      e.preventDefault();
      const delta = e.key === "ArrowRight" ? 1 : -1;
      const next = items[(idx + delta + items.length) % items.length];
      onChange?.(next.id);
      const buttons = listRef.current?.querySelectorAll<HTMLButtonElement>("[role='tab']");
      buttons?.[(idx + delta + items.length) % items.length]?.focus();
    }
    if (e.key === "Home") {
      e.preventDefault();
      onChange?.(items[0].id);
      listRef.current?.querySelectorAll<HTMLButtonElement>("[role='tab']")[0]?.focus();
    }
    if (e.key === "End") {
      e.preventDefault();
      const last = items[items.length - 1];
      onChange?.(last.id);
      listRef.current?.querySelectorAll<HTMLButtonElement>("[role='tab']")[items.length - 1]?.focus();
    }
  }

  return (
    <div>
      <div
        ref={listRef}
        role="tablist"
        aria-label={label}
        onKeyDown={handleKeyDown}
        className="flex gap-1 overflow-x-auto border-b border-line pb-px"
      >
        {items.map((item) => {
          const selected = item.id === activeItem?.id;
          return (
            <button
              key={item.id}
              role="tab"
              id={`${baseId}-tab-${item.id}`}
              aria-selected={selected}
              aria-controls={`${baseId}-panel-${item.id}`}
              tabIndex={selected ? 0 : -1}
              onClick={() => onChange?.(item.id)}
              className={cn(
                "inline-flex min-h-11 shrink-0 items-center gap-2 rounded-t-lg border-b-3 px-3 py-2 text-sm font-semibold",
                selected
                  ? "border-primary text-primary"
                  : "border-transparent text-muted hover:border-line hover:text-ink",
              )}
            >
              {item.label}
              {item.badge}
            </button>
          );
        })}
      </div>
      {activeItem ? (
        <div
          role="tabpanel"
          id={`${baseId}-panel-${activeItem.id}`}
          aria-labelledby={`${baseId}-tab-${activeItem.id}`}
          tabIndex={0}
          className="pt-4"
        >
          {activeItem.content}
        </div>
      ) : null}
    </div>
  );
}
