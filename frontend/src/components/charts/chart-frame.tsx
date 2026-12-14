"use client";

import { useEffect, useRef, useState } from "react";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/** Charts mount only when scrolled into view, keeping initial payloads small. */
export function LazyChart({ children, height = 240, label }: { children: React.ReactNode; height?: number; label: string }) {
  const ref = useRef<HTMLDivElement>(null);
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const node = ref.current;
    if (!node || visible) return;
    if (typeof IntersectionObserver === "undefined") {
      setVisible(true);
      return;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "120px" },
    );
    observer.observe(node);
    return () => observer.disconnect();
  }, [visible]);

  return (
    <div ref={ref} style={{ minHeight: height }} role="img" aria-label={label}>
      {visible ? children : <Skeleton className="w-full" style={{ height }} />}
    </div>
  );
}

export function ChartFrame({
  title,
  description,
  actions,
  children,
  height,
  empty,
  className,
}: {
  title: string;
  description?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  height?: number;
  empty?: boolean;
  className?: string;
}) {
  return (
    <section className={cn("rounded-xl border border-line bg-surface-elevated card-shadow", className)}>
      <div className="flex flex-wrap items-start justify-between gap-2 border-b border-line px-4 py-3">
        <div>
          <h2 className="text-base font-semibold text-ink">{title}</h2>
          {description ? <p className="text-sm text-muted">{description}</p> : null}
        </div>
        {actions}
      </div>
      <div className="px-2 py-4 sm:px-4">
        {empty ? (
          <p className="px-2 py-8 text-center text-sm text-muted">No series to plot yet.</p>
        ) : (
          <LazyChart height={height} label={title}>
            {children}
          </LazyChart>
        )}
      </div>
    </section>
  );
}
