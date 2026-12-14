"use client";

import { useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Controller, useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { Sprout, ShoppingBasket, Truck, Users } from "lucide-react";
import { AuthLayout } from "@/components/auth-layout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/lib/auth/auth-context";
import { NIGERIAN_STATES, dashboardPathForRole } from "@/lib/constants";
import { errorMessage } from "@/lib/api/client";
import { cn } from "@/lib/utils";
import type { Role } from "@/lib/api/types";

const ROLE_OPTIONS: { value: Role; label: string; description: string; icon: React.ComponentType<{ className?: string; "aria-hidden"?: boolean | "true" | "false" }> }[] = [
  { value: "farmer", label: "Farmer", description: "List produce and sell to verified buyers", icon: Sprout },
  { value: "buyer", label: "Buyer", description: "Post demand and source supply", icon: ShoppingBasket },
  { value: "transporter", label: "Transporter", description: "Declare vehicles and move deliveries", icon: Truck },
  { value: "cooperative_manager", label: "Cooperative", description: "Coordinate member supply and demand", icon: Users },
];

const schema = z
  .object({
    role: z.enum(["farmer", "buyer", "transporter", "cooperative_manager", "wholesaler", "retailer", "restaurant", "storage_provider"]),
    full_name: z.string().min(3, "Enter your full name."),
    email: z.string().email("Enter a valid email address."),
    phone: z
      .string()
      .optional()
      .refine((v) => !v || /^\+?[0-9\s-]{7,20}$/.test(v), "Enter a valid phone number, e.g. +2348030000000."),
    state: z.string().min(1, "Choose your state."),
    lga: z.string().optional(),
    password: z.string().min(8, "Use at least 8 characters."),
    confirm_password: z.string(),
  })
  .refine((values) => values.password === values.confirm_password, {
    path: ["confirm_password"],
    message: "Passwords do not match.",
  });

type FormValues = z.infer<typeof schema>;

export default function RegisterPage() {
  const router = useRouter();
  const { register: registerUser } = useAuth();
  const { toast } = useToast();
  const [serverError, setServerError] = useState<string | null>(null);

  const {
    register,
    control,
    handleSubmit,
    watch,
    formState: { errors, isSubmitting },
  } = useForm<FormValues>({
    resolver: zodResolver(schema),
    defaultValues: {
      role: "farmer",
      full_name: "",
      email: "",
      phone: "",
      state: "Kwara",
      lga: "",
      password: "",
      confirm_password: "",
    },
  });

  const role = watch("role");

  async function submit(values: FormValues) {
    setServerError(null);
    try {
      const user = await registerUser({
        role: values.role,
        full_name: values.full_name.trim(),
        email: values.email.trim().toLowerCase(),
        phone: values.phone?.trim() || undefined,
        password: values.password,
        state: values.state,
        lga: values.lga?.trim() || undefined,
      });
      toast({ title: "Account created", description: "Welcome to AGROCONNECT AI.", tone: "success" });
      const destination = dashboardPathForRole(user.role);
      router.replace(destination);
    } catch (err) {
      setServerError(errorMessage(err));
    }
  }

  return (
    <AuthLayout
      title="Create your account"
      subtitle="Pick your role. You can add the rest of your profile after signing in."
      footer={
        <>
          Already have an account?{" "}
          <Link href="/login" className="font-semibold text-primary underline">
            Sign in
          </Link>
        </>
      }
    >
      <form onSubmit={handleSubmit(submit)} className="space-y-4" noValidate>
        <fieldset>
          <legend className="mb-1.5 text-sm font-semibold text-ink">I am a…</legend>
          <div className="grid gap-2 sm:grid-cols-2">
            {ROLE_OPTIONS.map((option) => (
              <label
                key={option.value}
                className={cn(
                  "flex cursor-pointer items-start gap-2 rounded-lg border-2 p-3 text-sm",
                  role === option.value ? "border-primary bg-forest-50" : "border-line bg-surface-elevated hover:border-forest-300",
                )}
              >
                <input type="radio" value={option.value} className="mt-1 size-4 accent-forest-600" {...register("role")} />
                <span>
                  <span className="flex items-center gap-1.5 font-semibold text-ink">
                    <option.icon className="size-4 text-primary" aria-hidden="true" />
                    {option.label}
                  </span>
                  <span className="mt-0.5 block text-xs text-muted">{option.description}</span>
                </span>
              </label>
            ))}
          </div>
          {errors.role ? <p role="alert" className="mt-1 text-sm text-danger">{errors.role.message}</p> : null}
        </fieldset>

        <Input label="Full name" autoComplete="name" required error={errors.full_name?.message} {...register("full_name")} />
        <Input label="Email address" type="email" autoComplete="email" required error={errors.email?.message} {...register("email")} />
        <Input
          label="Phone number"
          type="tel"
          autoComplete="tel"
          optional
          hint="Used for WhatsApp updates and delivery calls."
          error={errors.phone?.message}
          {...register("phone")}
        />
        <div className="grid gap-4 sm:grid-cols-2">
          <Controller
            control={control}
            name="state"
            render={({ field }) => (
              <Select
                label="State"
                required
                value={field.value}
                onChange={field.onChange}
                options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))}
                error={errors.state?.message}
              />
            )}
          />
          <Input label="LGA" optional placeholder="e.g. Asa" error={errors.lga?.message} {...register("lga")} />
        </div>
        <Input
          label="Password"
          type="password"
          autoComplete="new-password"
          required
          hint="At least 8 characters. Avoid reusing a password from another site."
          error={errors.password?.message}
          {...register("password")}
        />
        <Input
          label="Confirm password"
          type="password"
          autoComplete="new-password"
          required
          error={errors.confirm_password?.message}
          {...register("confirm_password")}
        />

        {serverError ? (
          <div role="alert" className="rounded-lg border border-red-200 bg-danger-soft px-3 py-2 text-sm font-medium text-danger">
            {serverError}
          </div>
        ) : null}

        <Button type="submit" fullWidth loading={isSubmitting} loadingLabel="Creating account…">
          Create account
        </Button>
        <p className="text-xs text-muted">
          By creating an account you agree to keep listings and demand requests accurate. Verification is completed by
          platform staff.
        </p>
      </form>
    </AuthLayout>
  );
}
