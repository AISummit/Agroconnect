"use client";

import { useEffect, useState } from "react";
import { Gauge } from "lucide-react";
import { useLowDataPreference, useUpdateUserPreferences } from "@/lib/hooks/users";
import { useToast } from "@/components/ui/toast";
import { errorMessage } from "@/lib/api/client";
import { cn } from "@/lib/utils";

/**
 * Low-data mode: hides decorative imagery and heavy textures for slow or metered
 * connections. The value is persisted through `PUT /users/me/preferences` and the
 * class is mirrored onto <html> immediately so the change is visible before the
 * request settles.
 */
export function LowDataToggle({ compact }: { compact?: boolean }) {
  const preferences = useLowDataPreference();
  const update = useUpdateUserPreferences();
  const { toast } = useToast();
  const serverValue = Boolean(preferences.data?.low_data_mode);
  const [enabled, setEnabled] = useState(serverValue);

  useEffect(() => {
    setEnabled(serverValue);
  }, [serverValue]);

  function apply(next: boolean) {
    setEnabled(next);
    if (typeof document !== "undefined") document.documentElement.classList.toggle("low-data", next);
    update.mutate(
      { low_data_mode: next },
      {
        onError: (err) => {
          setEnabled(!next);
          if (typeof document !== "undefined") document.documentElement.classList.toggle("low-data", !next);
          toast({ title: "Could not save the preference", description: errorMessage(err), tone: "error" });
        },
        onSuccess: () => {
          toast({ title: next ? "Low-data mode on" : "Low-data mode off", tone: "success" });
        },
      },
    );
  }

  return (
    <div className={cn("flex items-center justify-between gap-3", compact ? "py-1" : "")}>
      <span className="flex items-center gap-2 text-sm text-ink">
        <Gauge className="size-4 text-muted" aria-hidden="true" />
        Low-data mode
      </span>
      <button
        type="button"
        role="switch"
        aria-checked={enabled}
        aria-label="Low-data mode"
        disabled={preferences.isLoading || update.isPending}
        onClick={() => apply(!enabled)}
        className={cn(
          "relative inline-flex h-6 w-11 shrink-0 items-center rounded-full border transition-colors disabled:opacity-60",
          enabled ? "border-primary bg-primary" : "border-line bg-surface-sunken",
        )}
      >
        <span
          className={cn(
            "inline-block size-4 rounded-full bg-white shadow transition-transform",
            enabled ? "translate-x-6" : "translate-x-1",
          )}
        />
      </button>
    </div>
  );
}
