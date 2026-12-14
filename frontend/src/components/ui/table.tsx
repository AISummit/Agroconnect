import { cn } from "@/lib/utils";

export function TableWrap({ children, className, label }: { children: React.ReactNode; className?: string; label?: string }) {
  return (
    <div className={cn("w-full overflow-x-auto rounded-lg border border-line", className)}>
      <table className="w-full min-w-[42rem] border-collapse text-left text-sm" aria-label={label}>
        {children}
      </table>
    </div>
  );
}

export function THead({ children }: { children: React.ReactNode }) {
  return <thead className="bg-surface-sunken text-xs uppercase tracking-wide text-muted">{children}</thead>;
}

export function TBody({ children }: { children: React.ReactNode }) {
  return <tbody className="divide-y divide-line bg-surface-elevated">{children}</tbody>;
}

export function TR({ children, className }: { children: React.ReactNode; className?: string }) {
  return <tr className={cn("align-middle", className)}>{children}</tr>;
}

export function TH({ children, className, scope = "col" }: { children: React.ReactNode; className?: string; scope?: "col" | "row" }) {
  return (
    <th scope={scope} className={cn("px-3 py-2.5 font-semibold", className)}>
      {children}
    </th>
  );
}

export function TD({ children, className }: { children: React.ReactNode; className?: string }) {
  return <td className={cn("px-3 py-3 text-ink", className)}>{children}</td>;
}
