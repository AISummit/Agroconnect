"use client";

import { useEffect, useState } from "react";
import { KeyRound, Monitor, Save, ShieldCheck, Smartphone, UserRound } from "lucide-react";
import { PageHeader } from "@/components/domain/page-header";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Select } from "@/components/ui/select";
import { Tabs } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
import { EmptyState } from "@/components/ui/empty-state";
import { ErrorState } from "@/components/ui/error-state";
import { useToast } from "@/components/ui/toast";
import { useAuth } from "@/lib/auth/auth-context";
import { useChangePassword, useUpdateProfile, useUploadAvatar, useUserPreferences, useUpdateUserPreferences } from "@/lib/hooks/users";
import { useAuthSessions, useDisableMfa, useEnableMfa, useRevokeSession, useVerifyMfa } from "@/lib/hooks/auth";
import { useNotificationPreferences, useUpdateNotificationPreferences, useTestNotification } from "@/lib/hooks/notifications";
import { itemsOf } from "@/lib/api/collection";
import { errorMessage } from "@/lib/api/client";
import { LANGUAGES, NIGERIAN_STATES, ROLE_LABELS } from "@/lib/constants";
import { formatDateTime, titleCase } from "@/lib/utils";

export default function SettingsPage() {
  const { user, refreshUser } = useAuth();
  const { toast } = useToast();
  const updateProfile = useUpdateProfile();
  const uploadAvatar = useUploadAvatar();
  const changePassword = useChangePassword();
  const userPrefs = useUserPreferences();
  const updateUserPrefs = useUpdateUserPreferences();
  const notifPrefs = useNotificationPreferences();
  const updateNotifPrefs = useUpdateNotificationPreferences();
  const testNotification = useTestNotification();
  const sessions = useAuthSessions();
  const revoke = useRevokeSession();
  const enableMfa = useEnableMfa();
  const verifyMfa = useVerifyMfa();
  const disableMfa = useDisableMfa();

  const [fullName, setFullName] = useState("");
  const [phone, setPhone] = useState("");
  const [state, setState] = useState("");
  const [lga, setLga] = useState("");
  const [locale, setLocale] = useState("en");
  const [lowData, setLowData] = useState(false);
  const [currentPassword, setCurrentPassword] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [mfaCode, setMfaCode] = useState("");
  const [channels, setChannels] = useState<Record<string, boolean>>({});
  const [categories, setCategories] = useState<Record<string, boolean>>({});

  useEffect(() => {
    if (!user) return;
    setFullName(user.full_name ?? "");
    setPhone(user.phone ?? "");
    setState(user.state ?? "");
    setLga(user.lga ?? "");
    setLocale(user.locale ?? "en");
  }, [user]);

  useEffect(() => {
    const prefs = userPrefs.data;
    if (!prefs) return;
    setLowData(Boolean(prefs.low_data_mode));
    if (typeof prefs.locale === "string") setLocale(prefs.locale);
  }, [userPrefs.data]);

  useEffect(() => {
    const prefs = notifPrefs.data;
    if (!prefs) return;
    setChannels(prefs.channels ?? { in_app: true, whatsapp: false, sms: false, email: false });
    setCategories(prefs.categories ?? { orders: true, quotes: true, logistics: true, market: true, risk: true, ai: true });
  }, [notifPrefs.data]);

  async function saveProfile() {
    try {
      await updateProfile.mutateAsync({ full_name: fullName.trim(), phone: phone.trim() || undefined, state: state || undefined, lga: lga.trim() || undefined, locale });
      await refreshUser();
      toast({ title: "Profile saved", tone: "success" });
    } catch (err) {
      toast({ title: "Could not save the profile", description: errorMessage(err), tone: "error" });
    }
  }

  async function savePreferences() {
    try {
      await updateUserPrefs.mutateAsync({ low_data_mode: lowData, locale, language: locale });
      document.documentElement.classList.toggle("low-data", lowData);
      await updateNotifPrefs.mutateAsync({ channels, categories, language: locale });
      toast({ title: "Preferences saved", description: "Low-data mode and notifications updated.", tone: "success" });
    } catch (err) {
      toast({ title: "Could not save preferences", description: errorMessage(err), tone: "error" });
    }
  }

  async function changePw() {
    if (newPassword.length < 8) {
      toast({ title: "Use at least 8 characters", tone: "error" });
      return;
    }
    try {
      await changePassword.mutateAsync({ current_password: currentPassword, new_password: newPassword });
      setCurrentPassword("");
      setNewPassword("");
      toast({ title: "Password changed", description: "Other sessions may be asked to sign in again.", tone: "success" });
    } catch (err) {
      toast({ title: "Could not change the password", description: errorMessage(err), tone: "error" });
    }
  }

  async function toggleChannel(name: string) {
    const next = { ...channels, [name]: !channels[name] };
    setChannels(next);
  }

  const sessionRows = itemsOf(sessions.data);

  const profilePanel = (
    <div className="space-y-4">
      {!user ? (
        <Skeleton className="h-32 w-full" />
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-4">
            <span className="flex size-16 items-center justify-center rounded-full bg-forest-100 font-display text-2xl font-semibold text-forest-800" aria-hidden="true">
              {user.full_name.slice(0, 1)}
            </span>
            <div>
              <p className="font-semibold text-ink">{user.full_name}</p>
              <p className="text-sm text-muted">{ROLE_LABELS[user.role] ?? user.role}</p>
              <label className="mt-1 inline-flex cursor-pointer items-center gap-1 text-sm font-semibold text-primary underline">
                Change avatar
                <input
                  type="file"
                  accept="image/jpeg,image/png,image/webp"
                  className="sr-only"
                  onChange={async (e) => {
                    const file = e.target.files?.[0];
                    if (!file) return;
                    try {
                      await uploadAvatar.mutateAsync(file);
                      await refreshUser();
                      toast({ title: "Avatar updated", tone: "success" });
                    } catch (err) {
                      toast({ title: "Could not upload the avatar", description: errorMessage(err), tone: "error" });
                    }
                  }}
                />
              </label>
            </div>
          </div>
          <div className="grid gap-4 sm:grid-cols-2">
            <Input label="Full name" required value={fullName} onChange={(e) => setFullName(e.target.value)} />
            <Input label="Phone" value={phone} onChange={(e) => setPhone(e.target.value)} />
            <Select label="State" value={state} onChange={(e) => setState(e.target.value)} placeholder="Choose a state" options={NIGERIAN_STATES.map((s) => ({ value: s, label: s }))} />
            <Input label="LGA" value={lga} onChange={(e) => setLga(e.target.value)} />
            <Select label="Language" value={locale} onChange={(e) => setLocale(e.target.value)} options={LANGUAGES} />
            <Input label="Email" value={user.email ?? "—"} readOnly hint="Contact support to change your email; the API treats it as an identity key." />
          </div>
          <Button onClick={saveProfile} loading={updateProfile.isPending}>
            <Save className="size-4" aria-hidden="true" /> Save profile
          </Button>
        </>
      )}
    </div>
  );

  const preferencesPanel = (
    <div className="space-y-4" id="preferences">
      {userPrefs.isLoading || notifPrefs.isLoading ? (
        <Skeleton className="h-40 w-full" />
      ) : userPrefs.isError && notifPrefs.isError ? (
        <ErrorState error={userPrefs.error} onRetry={() => void userPrefs.refetch()} title="Preferences unavailable" />
      ) : (
        <>
          <fieldset>
            <legend className="mb-2 text-sm font-semibold text-ink">Low-data mode</legend>
            <label className="flex items-center gap-2 text-sm">
              <input type="checkbox" checked={lowData} onChange={(e) => setLowData(e.target.checked)} className="size-4 accent-forest-600" />
              Hide decorative imagery and reduce data use on this device.
            </label>
          </fieldset>

          <fieldset>
            <legend className="mb-2 text-sm font-semibold text-ink">Notification channels</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {["in_app", "whatsapp", "sms", "email"].map((channel) => (
                <label key={channel} className="flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm">
                  <input type="checkbox" checked={Boolean(channels[channel])} onChange={() => toggleChannel(channel)} className="size-4 accent-forest-600" />
                  {titleCase(channel)}
                  <Badge tone="outline" className="ml-auto">Provider decides delivery</Badge>
                </label>
              ))}
            </div>
          </fieldset>

          <fieldset>
            <legend className="mb-2 text-sm font-semibold text-ink">Notification categories</legend>
            <div className="grid gap-2 sm:grid-cols-2">
              {["orders", "quotes", "logistics", "market", "risk", "ai"].map((category) => (
                <label key={category} className="flex items-center gap-2 rounded-lg border border-line px-3 py-2 text-sm">
                  <input
                    type="checkbox"
                    checked={categories[category] !== false}
                    onChange={() => setCategories((prev) => ({ ...prev, [category]: prev[category] === false }))}
                    className="size-4 accent-forest-600"
                  />
                  {titleCase(category)}
                </label>
              ))}
            </div>
          </fieldset>

          <div className="flex flex-wrap gap-2">
            <Button onClick={savePreferences} loading={updateUserPrefs.isPending || updateNotifPrefs.isPending}>
              <Save className="size-4" aria-hidden="true" /> Save preferences
            </Button>
            <Button
              variant="outline"
              loading={testNotification.isPending}
              onClick={async () => {
                try {
                  await testNotification.mutateAsync({ title: "Test notification", body: "Sent from the AGROCONNECT settings page." });
                  toast({ title: "Test notification queued", tone: "success" });
                } catch (err) {
                  toast({ title: "Could not send the test", description: errorMessage(err), tone: "error" });
                }
              }}
            >
              Send test notification
            </Button>
          </div>
        </>
      )}
    </div>
  );

  const securityPanel = (
    <div className="space-y-5">
      <div className="space-y-3">
        <h3 className="text-sm font-semibold text-ink">Change password</h3>
        <div className="grid gap-3 sm:grid-cols-2">
          <Input label="Current password" type="password" value={currentPassword} onChange={(e) => setCurrentPassword(e.target.value)} autoComplete="current-password" />
          <Input label="New password" type="password" value={newPassword} onChange={(e) => setNewPassword(e.target.value)} autoComplete="new-password" hint="At least 8 characters." />
        </div>
        <Button onClick={changePw} loading={changePassword.isPending}>
          <KeyRound className="size-4" aria-hidden="true" /> Update password
        </Button>
      </div>

      <div className="space-y-2 border-t border-line pt-4">
        <h3 className="text-sm font-semibold text-ink">Multi-factor authentication</h3>
        <p className="text-sm text-muted">Status: <strong className="text-ink">{user?.mfa_enabled ? "Enabled" : "Disabled"}</strong></p>
        <div className="flex flex-wrap items-end gap-2">
          <Input label="Verification code" value={mfaCode} onChange={(e) => setMfaCode(e.target.value)} hint="Six-digit code from your authenticator." />
          {!user?.mfa_enabled ? (
            <Button variant="outline" loading={enableMfa.isPending} onClick={async () => {
              try {
                await enableMfa.mutateAsync();
                toast({ title: "MFA setup started", description: "Confirm with a code to finish.", tone: "success" });
              } catch (err) {
                toast({ title: "Could not start MFA", description: errorMessage(err), tone: "error" });
              }
            }}>Enable MFA</Button>
          ) : null}
          <Button variant="outline" loading={verifyMfa.isPending} onClick={async () => {
            try {
              await verifyMfa.mutateAsync({ code: mfaCode });
              await refreshUser();
              toast({ title: "Code verified", tone: "success" });
            } catch (err) {
              toast({ title: "Could not verify the code", description: errorMessage(err), tone: "error" });
            }
          }}>Verify code</Button>
          {user?.mfa_enabled ? (
            <Button variant="danger" loading={disableMfa.isPending} onClick={async () => {
              try {
                await disableMfa.mutateAsync({ code: mfaCode || undefined });
                await refreshUser();
                toast({ title: "MFA disabled", tone: "success" });
              } catch (err) {
                toast({ title: "Could not disable MFA", description: errorMessage(err), tone: "error" });
              }
            }}>Disable</Button>
          ) : null}
        </div>
      </div>
    </div>
  );

  const sessionsPanel = (
    <div>
      {sessions.isLoading ? (
        <Skeleton className="h-32 w-full" />
      ) : sessions.isError ? (
        <ErrorState error={sessions.error} onRetry={() => void sessions.refetch()} title="Sessions unavailable" />
      ) : sessionRows.length === 0 ? (
        <EmptyState title="No active sessions" description="The sessions endpoint returned no refresh tokens." icon={<Monitor className="size-6" aria-hidden="true" />} />
      ) : (
        <ul className="space-y-2">
          {sessionRows.map((session) => (
            <li key={session.id} className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-line px-3 py-2">
              <div className="min-w-0">
                <p className="flex items-center gap-2 text-sm font-semibold text-ink">
                  {/mobile|android|iphone/i.test(session.user_agent ?? "") ? <Smartphone className="size-4" aria-hidden="true" /> : <Monitor className="size-4" aria-hidden="true" />}
                  <span className="truncate">{session.user_agent ?? "Unknown device"}</span>
                  {session.current ? <Badge tone="success">This device</Badge> : null}
                </p>
                <p className="text-xs text-muted">
                  {session.ip_address ?? "IP not recorded"} · signed in {formatDateTime(session.created_at)} · expires {formatDateTime(session.expires_at)}
                </p>
              </div>
              {!session.current ? (
                <Button
                  size="sm"
                  variant="outline"
                  loading={revoke.isPending}
                  onClick={async () => {
                    try {
                      await revoke.mutateAsync(session.id);
                      toast({ title: "Session revoked", tone: "success" });
                    } catch (err) {
                      toast({ title: "Could not revoke the session", description: errorMessage(err), tone: "error" });
                    }
                  }}
                >
                  Revoke
                </Button>
              ) : null}
            </li>
          ))}
        </ul>
      )}
    </div>
  );

  return (
    <>
      <PageHeader title="Settings" description="Profile, language, notifications, low-data mode, password and sessions." />
      <Card>
        <CardHeader title="Account" description={user ? `${user.email ?? user.phone ?? ""} · ${ROLE_LABELS[user.role] ?? user.role}` : "Loading account…"} />
        <CardContent>
          <Tabs
            label="Settings sections"
            items={[
              { id: "profile", label: "Profile", content: profilePanel },
              { id: "preferences", label: "Preferences", content: preferencesPanel },
              { id: "security", label: "Security", content: securityPanel },
              { id: "sessions", label: "Sessions", content: sessionsPanel },
            ]}
          />
        </CardContent>
      </Card>
      <p className="mt-3 inline-flex items-center gap-2 text-xs text-muted">
        <ShieldCheck className="size-3.5 text-primary" aria-hidden="true" /> Password changes revoke refresh tokens server-side; device sessions are listed from the API.
        <UserRound className="ml-2 size-3.5" aria-hidden="true" /> Language options: English, Yorùbá, Hausa, Igbo.
      </p>
    </>
  );
}
