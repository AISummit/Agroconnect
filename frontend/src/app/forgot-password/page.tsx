"use client";

import { useState } from "react";
import Link from "next/link";
import { useForm } from "react-hook-form";
import { zodResolver } from "@hookform/resolvers/zod";
import { z } from "zod";
import { KeyRound, MailCheck } from "lucide-react";
import { AuthLayout } from "@/components/auth-layout";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Tabs } from "@/components/ui/tabs";
import { useToast } from "@/components/ui/toast";
import { useForgotPassword, useResetPassword } from "@/lib/hooks/auth";
import { errorMessage } from "@/lib/api/client";

const requestSchema = z.object({
  identifier: z.string().min(3, "Enter the email or phone number on your account."),
});

const resetSchema = z
  .object({
    token: z.string().min(4, "Paste the reset token from your message."),
    password: z.string().min(8, "Use at least 8 characters."),
    confirm: z.string(),
  })
  .refine((v) => v.password === v.confirm, { path: ["confirm"], message: "Passwords do not match." });

type RequestValues = z.infer<typeof requestSchema>;
type ResetValues = z.infer<typeof resetSchema>;

export default function ForgotPasswordPage() {
  const { toast } = useToast();
  const requestReset = useForgotPassword();
  const resetPassword = useResetPassword();
  const [sentTo, setSentTo] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState("request");
  const [error, setError] = useState<string | null>(null);

  const requestForm = useForm<RequestValues>({ resolver: zodResolver(requestSchema), defaultValues: { identifier: "" } });
  const resetForm = useForm<ResetValues>({
    resolver: zodResolver(resetSchema),
    defaultValues: { token: "", password: "", confirm: "" },
  });

  async function onRequest(values: RequestValues) {
    setError(null);
    try {
      await requestReset.mutateAsync({ identifier: values.identifier.trim() });
      setSentTo(values.identifier.trim());
      setActiveTab("reset");
      toast({
        title: "Reset requested",
        description: "If the account exists, a reset token has been issued. Check your email or SMS.",
        tone: "success",
      });
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  async function onReset(values: ResetValues) {
    setError(null);
    try {
      await resetPassword.mutateAsync({ token: values.token.trim(), password: values.password });
      toast({ title: "Password updated", description: "Sign in with your new password.", tone: "success" });
      resetForm.reset();
    } catch (err) {
      setError(errorMessage(err));
    }
  }

  const requestPanel = (
    <form onSubmit={requestForm.handleSubmit(onRequest)} className="space-y-4" noValidate>
      <Input
        label="Email or phone"
        autoComplete="username"
        required
        error={requestForm.formState.errors.identifier?.message}
        {...requestForm.register("identifier")}
      />
      {error ? (
        <div role="alert" className="rounded-lg border border-red-200 bg-danger-soft px-3 py-2 text-sm font-medium text-danger">
          {error}
        </div>
      ) : null}
      <Button type="submit" fullWidth loading={requestReset.isPending} loadingLabel="Sending…">
        <MailCheck className="size-4" aria-hidden="true" />
        Send reset instructions
      </Button>
      {sentTo ? (
        <p role="status" className="rounded-lg border border-forest-200 bg-forest-50 px-3 py-2 text-sm text-forest-800">
          Reset requested for <strong>{sentTo}</strong>. Use the token from the message in the next tab.
        </p>
      ) : null}
    </form>
  );

  const resetPanel = (
    <form onSubmit={resetForm.handleSubmit(onReset)} className="space-y-4" noValidate>
      <Input
        label="Reset token"
        required
        hint="The token from the reset email or SMS."
        error={resetForm.formState.errors.token?.message}
        {...resetForm.register("token")}
      />
      <Input
        label="New password"
        type="password"
        autoComplete="new-password"
        required
        error={resetForm.formState.errors.password?.message}
        {...resetForm.register("password")}
      />
      <Input
        label="Confirm new password"
        type="password"
        autoComplete="new-password"
        required
        error={resetForm.formState.errors.confirm?.message}
        {...resetForm.register("confirm")}
      />
      {error ? (
        <div role="alert" className="rounded-lg border border-red-200 bg-danger-soft px-3 py-2 text-sm font-medium text-danger">
          {error}
        </div>
      ) : null}
      <Button type="submit" fullWidth loading={resetPassword.isPending} loadingLabel="Updating…">
        <KeyRound className="size-4" aria-hidden="true" />
        Set new password
      </Button>
    </form>
  );

  return (
    <AuthLayout
      title="Reset your password"
      subtitle="Request a reset token, then set a new password."
      footer={
        <>
          Remembered it?{" "}
          <Link href="/login" className="font-semibold text-primary underline">
            Back to sign in
          </Link>
        </>
      }
    >
      <Tabs
        label="Password reset"
        value={activeTab}
        onChange={setActiveTab}
        items={[
          { id: "request", label: "Request reset", content: requestPanel },
          { id: "reset", label: "I have a token", content: resetPanel },
        ]}
      />
    </AuthLayout>
  );
}
