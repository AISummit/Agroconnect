/**
 * Login with email *or* phone (the API takes a single `identifier`).
 * Seeds from docs/BUILD_CONTRACT.md are one tap away because this is a demo build.
 */
import { Redirect, useRouter } from "expo-router";
import React, { useState } from "react";
import { KeyboardAvoidingView, Platform, ScrollView, StyleSheet, Text, View } from "react-native";
import { SafeAreaView } from "react-native-safe-area-context";

import { ApiError } from "../src/api/client";
import { useAuth } from "../src/auth/AuthProvider";
import { Button, Chip, ChipRow, Field, Notice } from "../src/components/ui";
import { fieldErrors, loginSchema } from "../src/lib/validation";
import { useSettings } from "../src/settings/SettingsProvider";
import { colors, fontSize, spacing } from "../src/theme/tokens";

const DEMO_ACCOUNTS = [
  { label: "Farmer · Amina", identifier: "amina.farmer@agroconnect.ng" },
  { label: "Farmer · Tunde", identifier: "tunde.farmer@agroconnect.ng" },
  { label: "Wholesaler", identifier: "buyer.a@agroconnect.ng" },
  { label: "Retailer", identifier: "buyer.b@agroconnect.ng" },
  { label: "Cooperative", identifier: "manager@ilorun-coop.ng".replace("ilorun", "ilorin") },
  { label: "Transporter", identifier: "musa.transport@agroconnect.ng" },
  { label: "Admin", identifier: "admin@agroconnect.ng" },
];

export default function LoginScreen() {
  const { status, signIn } = useAuth();
  const { t, language, setLanguage } = useSettings();
  const router = useRouter();
  const [identifier, setIdentifier] = useState("");
  const [password, setPassword] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [formError, setFormError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  if (status === "authenticated") return <Redirect href="/(app)/(tabs)" />;

  const submit = async () => {
    setFormError(null);
    const parsed = loginSchema.safeParse({ identifier, password });
    if (!parsed.success) {
      setErrors(fieldErrors(parsed.error));
      return;
    }
    setErrors({});
    setSubmitting(true);
    try {
      await signIn(parsed.data.identifier, parsed.data.password);
      router.replace("/(app)/(tabs)");
    } catch (error) {
      if (error instanceof ApiError && error.isNetworkError) {
        setFormError("No connection. Move to where there is network and try again.");
      } else if (error instanceof ApiError) {
        setFormError(error.message || t("invalidLogin"));
      } else {
        setFormError(t("invalidLogin"));
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <SafeAreaView style={styles.safe}>
      <KeyboardAvoidingView behavior={Platform.OS === "ios" ? "padding" : undefined} style={{ flex: 1 }}>
        <ScrollView contentContainerStyle={styles.content} keyboardShouldPersistTaps="handled">
          <View style={styles.hero}>
            <Text style={styles.brand}>{t("appName")}</Text>
            <Text style={styles.tagline}>{t("tagline")}</Text>
          </View>

          <View style={styles.card}>
            <Text style={styles.title}>{t("signInTitle")}</Text>
            <Text style={styles.subtitle}>{t("signInSubtitle")}</Text>

            {formError ? <Notice tone="danger">{formError}</Notice> : null}

            <Field
              label={t("identifier")}
              value={identifier}
              onChangeText={setIdentifier}
              autoCapitalize="none"
              autoCorrect={false}
              keyboardType="email-address"
              textContentType="username"
              placeholder="amina.farmer@agroconnect.ng"
              error={errors.identifier}
              required
            />
            <Field
              label={t("password")}
              value={password}
              onChangeText={setPassword}
              secureTextEntry
              textContentType="password"
              error={errors.password}
              required
            />
            <Button title={submitting ? t("signingIn") : t("signIn")} onPress={submit} loading={submitting} />

            <View style={{ marginTop: spacing.xl }}>
              <Text style={styles.demoTitle}>{t("demoAccounts")}</Text>
              <ChipRow>
                {DEMO_ACCOUNTS.map((account) => (
                  <Chip
                    key={account.identifier}
                    label={account.label}
                    selected={identifier === account.identifier}
                    onPress={() => {
                      setIdentifier(account.identifier);
                      setPassword("Demo1234!");
                    }}
                  />
                ))}
              </ChipRow>
            </View>

            <View style={styles.languageRow}>
              <Text style={styles.languageLabel}>{t("language")}</Text>
              <Chip label={t("english")} selected={language === "en"} onPress={() => void setLanguage("en")} />
              <Chip label={t("yoruba")} selected={language === "yo"} onPress={() => void setLanguage("yo")} />
            </View>
          </View>
        </ScrollView>
      </KeyboardAvoidingView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safe: { flex: 1, backgroundColor: colors.surface },
  content: { padding: spacing.lg, paddingBottom: spacing.xxl },
  hero: { paddingVertical: spacing.xl },
  brand: { fontSize: 34, fontWeight: "800", color: colors.forest800 },
  tagline: { fontSize: fontSize.bodyLarge, color: colors.muted, marginTop: spacing.sm, lineHeight: 26 },
  card: {
    backgroundColor: colors.surfaceElevated,
    borderRadius: 16,
    borderWidth: 1,
    borderColor: colors.line,
    padding: spacing.lg,
  },
  title: { fontSize: fontSize.heading, fontWeight: "700", color: colors.ink },
  subtitle: { fontSize: fontSize.body, color: colors.muted, marginTop: spacing.xs, marginBottom: spacing.lg },
  demoTitle: { fontSize: fontSize.body, fontWeight: "700", color: colors.ink, marginBottom: spacing.sm },
  languageRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm, marginTop: spacing.lg },
  languageLabel: { fontSize: fontSize.body, color: colors.muted, marginRight: spacing.sm },
});
