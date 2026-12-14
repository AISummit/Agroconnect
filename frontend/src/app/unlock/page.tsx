"use client";

import { Suspense, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";

function UnlockForm() {
  const router = useRouter();
  const params = useSearchParams();
  const [code, setCode] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const response = await fetch("/api/unlock", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ code }),
      });
      if (!response.ok) {
        setError("That code is not correct.");
        return;
      }
      const next = params.get("next") || "/";
      router.replace(next);
      router.refresh();
    } catch {
      setError("Could not reach the server. Try again.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="w-full space-y-4">
      <label className="block text-sm font-medium text-ink" htmlFor="access-code">Access code</label>
      <input
        id="access-code"
        type="password"
        autoFocus
        required
        value={code}
        onChange={(event) => setCode(event.target.value)}
        className="w-full rounded-lg border border-line bg-surface px-3 py-2 text-ink outline-none focus:border-primary"
      />
      {error ? <p className="text-sm text-danger">{error}</p> : null}
      <button type="submit" disabled={busy} className="w-full rounded-lg bg-forest-600 px-4 py-2 font-semibold text-white disabled:opacity-60">
        {busy ? "Checking..." : "Enter AGROCONNECT"}
      </button>
      <p className="text-xs text-muted">This deployment is protected by a shared access code. Ask the owner for it.</p>
    </form>
  );
}

export default function UnlockPage() {
  return (
    <main className="flex min-h-screen items-center justify-center bg-sand-100 px-4">
      <div className="w-full max-w-md space-y-6 rounded-2xl border border-line bg-surface p-8 shadow-sm">
        <div className="space-y-1">
          <p className="text-xs font-semibold uppercase tracking-[0.18em] text-forest-700">AGROCONNECT AI</p>
          <h1 className="font-display text-2xl font-semibold text-ink">Private preview</h1>
        </div>
        <Suspense fallback={null}>
          <UnlockForm />
        </Suspense>
      </div>
    </main>
  );
}
