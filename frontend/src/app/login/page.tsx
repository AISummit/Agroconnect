"use client";

import { Suspense, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Eye, EyeOff, LogIn } from "lucide-react";
import { AuthLayout } from "@/components/auth-layout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/lib/auth/auth-context";
import { DEMO_ACCOUNTS, DEMO_PASSWORD, EXTRA_DEMO_ACCOUNTS, ROLE_LABELS, dashboardPathForRole, type DemoAccount } from "@/lib/constants";
import { errorMessage } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import type { User } from "@/lib/api/types";

const schema = z.object({
  identifier: z.string().min(3, "Enter your email address or phone number."),
  password: z.string().min(1, "Enter your password."),
});

type FormValues = z.infer<typeof schema>;

function dashboardFor(user: User): string {
  return dashboardPathForRole(user.role);
}

function LoginForm() {
  const router = useRouter();
  const params = useSearchParams();
  const { login } = useAuth();
  const { toast } = useToast();
  const [showPassword, setShowPassword] = useState(false);
  const [serverError, setServerError] = useState<string | null>(null);
  const [demoBusy, setDemoBusy] = useState<string | null>(null);

  const {
    register,
    handleSubmit,
    setValue,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: { identifier: "", password: "" },
  });

  const next = params.get("next");

  async function submit(values: FormValues) {
    setServerError(null);
    try {
      const user = await login(values.identifier.trim(), values.password);
      toast({ title: `Welcome back, ${user.full_name.split(" ")[0]}`, tone: "success" });
      router.replace(next && next.startsWith("/") ? next : dashboardFor(user));
    } catch (err) {
      setServerError(errorMessage(err));
    }
  }

  async function demoLogin(account: DemoAccount) {
    setServerError(null);
    setDemoBusy(account.key);
    setValue("identifier", account.email);
    setValue("password", DEMO_PASSWORD);
    try {
      const user = await login(account.email, DEMO_PASSWORD);
      toast({ title: `Signed in as ${ROLE_LABELS[account.role] ?? account.role}`, description: "Seeded demo account.", tone: "success" });
      router.replace(next && next.startsWith("/") ? next : dashboardFor(user));
    } catch (err) {
      setServerError(errorMessage(err));
    } finally {
      setDemoBusy(null);
    }
  }

  return (
    <AuthLayout
      title="Sign in"
      subtitle="Use your email or phone number. Demo accounts below sign in with one click."
      footer={
        <>
          New to AGROCONNECT?{" "}
          <Link href="/register" className="font-semibold text-primary underline">
            Create an account
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit(submit)} className="space-y-4" noValidate>
        <Input
          label="Email or phone"
          type="text"
          autoComplete="username"
          placeholder="amina.farmer@agroconnect.ng"
          required
          error={errors.identifier?.message}
          {...register("identifier")}
        />
        <div className="relative">
          <Input
            label="Password"
            type={showPassword ? "text" : "password"}
            autoComplete="current-password"
            placeholder="Your password"
            required
            error={errors.password?.message}
            {...register("password")}
          />
          <button
            type="button"
            onClick={() => setShowPassword((v) => !v)}
            className="absolute right-2 top-8 rounded p-2 text-muted hover:text-ink"
            aria-label={showPassword ? "Hide password" : "Show password"}
          >
            {showPassword ? <EyeOff className="size-4" aria-hidden="true" /> : <Eye className="size-4" aria-hidden="true" />}
          </button>
        </div>

        {serverError ? (
          <div role="alert" className="rounded-lg border border-red-200 bg-danger-soft px-3 py-2 text-sm font-medium text-danger">
            {serverError}
          </div>
        ) : null}

        <div className="flex items-center justify-between gap-3">
          <Link href="/forgot-password" className="text-sm font-semibold text-primary underline">
            Forgot password?
          </Link>
          <span className="text-xs text-muted">Sessions are refreshed automatically.</span>
        </div>

        <Button type="submit" fullWidth loading={isSubmitting} loadingLabel="Signing in…">
          <LogIn className="size-4" aria-hidden="true" />
          Sign in
        </Button>
      </form>

      <section aria-labelledby="demo-heading" className="mt-7 rounded-xl border border-line bg-surface-elevated p-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 id="demo-heading" className="text-sm font-bold uppercase tracking-wide text-muted">
            Demo accounts
          </h2>
          <span className="rounded-full bg-forest-50 px-2 py-0.5 text-xs font-semibold text-forest-800">
            Password: {DEMO_PASSWORD}
          </span>
        </div>
        <p className="mt-1 text-xs text-muted">
          Seeded accounts from the build contract. Each one opens the dashboard for its role.
        </p>
        <div className="mt-3 grid gap-2 sm:grid-cols-2">
          {DEMO_ACCOUNTS.map((account) => (
            <button
              key={account.key}
              type="button"
              onClick={() => demoLogin(account)}
              disabled={demoBusy !== null}
              className={cn(
                "flex min-h-14 items-center justify-between gap-2 rounded-lg border-2 border-line bg-surface px-3 py-2 text-left hover:border-primary disabled:opacity-60",
                demoBusy === account.key && "border-primary",
              )}
            >
              <span className="min-w-0">
                <span className="block text-sm font-semibold text-ink">{account.label}</span>
                <span className="block truncate text-xs text-muted">{account.email}</span>
              </span>
              <span className="text-xs font-semibold text-primary">
                {demoBusy === account.key ? "Signing in…" : "Use"}
              </span>
            </button>
          ))}
        </div>
        <details className="mt-2">
          <summary className="cursor-pointer text-xs font-semibold text-primary">More demo roles</summary>
          <div className="mt-2 grid gap-2 sm:grid-cols-2">
            {EXTRA_DEMO_ACCOUNTS.map((account) => (
              <button
                key={account.key}
                type="button"
                onClick={() => demoLogin(account)}
                disabled={demoBusy !== null}
                className="rounded-lg border border-line bg-surface px-3 py-2 text-left text-xs hover:border-primary disabled:opacity-60"
              >
                <span className="block font-semibold text-ink">{account.label}</span>
                <span className="block truncate text-muted">{account.email}</span>
              </button>
            ))}
          </div>
        </details>
      </section>
    </AuthLayout>
  );
}

export default function LoginPage() {
  return (
    <Suspense
      fallback={
        <div className="mx-auto max-w-md px-4 py-16">
          <Skeleton className="h-8 w-40" />
          <Skeleton className="mt-4 h-64 w-full" />
        </div>
      }
    >
      <LoginForm />
    </Suspense>
  );
}
