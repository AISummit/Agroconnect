/**
 * Settings: language, low-data mode, push registration, sync queue and account.
 */
import Constants from "expo-constants";
import { useRouter } from "expo-router";
import React, { useState } from "react";
import { StyleSheet, Switch, Text, View } from "react-native";

import { API_BASE_URL } from "../../../src/api/client";
import { useAuth } from "../../../src/auth/AuthProvider";
import { Badge, Button, Card, Chip, ChipRow, KeyValue, Notice, Screen, SectionTitle } from "../../../src/components/ui";
import { SyncIndicator } from "../../../src/components/SyncIndicator";
import { formatRelative, titleCase } from "../../../src/lib/format";
import { registerForPush } from "../../../src/notifications/push";
import { useSettings } from "../../../src/settings/SettingsProvider";
import { useSync } from "../../../src/sync/SyncProvider";
import { syncEngine } from "../../../src/sync/syncEngine";
import { colors, fontSize, spacing } from "../../../src/theme/tokens";

export default function SettingsScreen() {
  const { t, language, setLanguage, lowDataMode, setLowDataMode, pending: prefsPending } = useSettings();
  const { user, role, signOut, refreshUser } = useAuth();
  const sync = useSync();
  const router = useRouter();
  const [pushState, setPushState] = useState<string | null>(null);
  const [pushBusy, setPushBusy] = useState(false);

  const enablePush = async () => {
    setPushBusy(true);
    setPushState(null);
    try {
      const result = await registerForPush(true);
      if (result.ok) {
        setPushState(`Registered for push (${result.platform}). Token stored in users/me/preferences → extra.fcm_token.`);
      } else {
        setPushState(result.message);
      }
    } finally {
      setPushBusy(false);
    }
  };

  return (
    <Screen refreshing={sync.syncing} onRefresh={() => void syncEngine.runSync("settings")}>
      <Text style={styles.heading}>{t("settings")}</Text>
      <SyncIndicator showWhenClean />

      <SectionTitle>{t("queue")}</SectionTitle>
      <Card>
        <KeyValue label={t("queue")} value={sync.pending === 0 ? t("queueEmpty") : t("queueCount", { count: sync.pending })} />
        <KeyValue label={t("status")} value={sync.online ? t("online") : t("offline")} />
        <KeyValue label={t("syncedAll")} value={sync.lastSyncedAt ? formatRelative(sync.lastSyncedAt) : "—"} />
        {sync.conflicts > 0 ? <KeyValue label={t("conflictTitle")} value={String(sync.conflicts)} /> : null}
        {sync.lastError ? <Text style={styles.error}>{sync.lastError}</Text> : null}
        <View style={{ marginTop: spacing.sm }}>
          <Button title={sync.syncing ? t("syncing") : t("syncNow")} loading={sync.syncing} onPress={() => void syncEngine.runSync("settings")} />
        </View>
      </Card>

      <SectionTitle>{t("language")}</SectionTitle>
      <ChipRow>
        <Chip label={t("english")} selected={language === "en"} onPress={() => void setLanguage("en")} />
        <Chip label={t("yoruba")} selected={language === "yo"} onPress={() => void setLanguage("yo")} />
      </ChipRow>
      {prefsPending ? <Text style={styles.hint}>Saved on the phone; will sync with the server when online.</Text> : null}

      <SectionTitle>{t("lowDataMode")}</SectionTitle>
      <Card>
        <View style={styles.switchRow}>
          <Text style={styles.switchLabel}>{t("lowDataHint")}</Text>
          <Switch
            value={lowDataMode}
            onValueChange={(value) => void setLowDataMode(value)}
            accessibilityLabel={t("lowDataMode")}
            trackColor={{ false: colors.sand300, true: colors.fresh400 }}
            thumbColor={lowDataMode ? colors.primary : colors.white}
          />
        </View>
      </Card>

      <SectionTitle>{t("pushNotifications")}</SectionTitle>
      <Card>
        <Text style={styles.hint}>{t("pushHint")}</Text>
        <Button title={t("enablePush")} variant="secondary" loading={pushBusy} onPress={() => void enablePush()} />
        {pushState ? <Notice tone="info">{pushState}</Notice> : null}
      </Card>

      <SectionTitle>{t("accountStatus")}</SectionTitle>
      <Card>
        <KeyValue label="Name" value={user?.full_name ?? "—"} />
        <KeyValue label="Role" value={titleCase(role)} />
        <KeyValue label={t("identifier")} value={user?.email ?? user?.phone ?? "—"} />
        <KeyValue label={t("verified")} value={user?.is_verified ? t("verified") : t("notVerified")} />
        <Badge label={titleCase(user?.verification_status ?? "pending")} tone={user?.is_verified ? "success" : "warning"} />
        <View style={{ marginTop: spacing.sm }}>
          <Button title={t("updateAvailable")} variant="secondary" compact onPress={() => void refreshUser()} />
        </View>
      </Card>

      <SectionTitle>{t("home")}</SectionTitle>
      <View style={{ gap: spacing.sm }}>
        <Button title={t("myListings")} variant="secondary" onPress={() => router.push("/my-listings")} />
        <Button title={t("demandRequests")} variant="secondary" onPress={() => router.push("/demand")} />
        <Button title={t("notifications")} variant="secondary" onPress={() => router.push("/notifications")} />
      </View>

      <SectionTitle>{t("about")}</SectionTitle>
      <Card>
        <KeyValue label={t("apiBase")} value={API_BASE_URL} />
        <KeyValue label={t("version")} value={String(Constants.expoConfig?.version ?? "1.0.0")} />
      </Card>

      <Button title={t("signOut")} variant="danger" onPress={() => void signOut()} />
    </Screen>
  );
}

const styles = StyleSheet.create({
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, marginBottom: spacing.md },
  switchRow: { flexDirection: "row", alignItems: "center", gap: spacing.md },
  switchLabel: { flex: 1, fontSize: fontSize.body, color: colors.ink, lineHeight: 22 },
  hint: { fontSize: fontSize.caption, color: colors.muted, marginBottom: spacing.sm },
  error: { fontSize: fontSize.caption, color: colors.danger, marginTop: spacing.xs },
});
