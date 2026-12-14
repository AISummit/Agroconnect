/**
 * Visible sync state: connection, queue count and manual retry.
 * A farmer must always be able to tell whether the last listing actually left
 * the phone, so this is on every screen that can create or edit data.
 */
import React from "react";
import { ActivityIndicator, Pressable, StyleSheet, Text, View } from "react-native";

import { useSettings } from "../settings/SettingsProvider";
import { useSync } from "../sync/SyncProvider";
import { syncEngine } from "../sync/syncEngine";
import { colors, fontSize, radius, spacing, TOUCH_TARGET } from "../theme/tokens";

export function SyncIndicator({ showWhenClean = false }: { showWhenClean?: boolean }) {
  const sync = useSync();
  const { t } = useSettings();

  const clean = sync.online && sync.pending === 0 && sync.conflicts === 0 && !sync.syncing;
  if (clean && !showWhenClean) return null;

  const tone = !sync.online ? colors.warning : sync.conflicts > 0 ? colors.danger : colors.forest700;
  const background = !sync.online ? colors.warningSoft : sync.conflicts > 0 ? colors.dangerSoft : colors.accentSoft;

  let label = t("syncedAll");
  if (!sync.online) {
    label = sync.pending > 0 ? `${t("offline")} · ${t("queueCount", { count: sync.pending })}` : t("offline");
  } else if (sync.syncing) {
    label = t("syncing");
  } else if (sync.conflicts > 0) {
    label = `${t("conflictTitle")} (${sync.conflicts})`;
  } else if (sync.pending > 0) {
    label = t("queueCount", { count: sync.pending });
  }

  return (
    <Pressable
      onPress={() => {
        void syncEngine.runSync("indicator");
      }}
      accessibilityRole="button"
      accessibilityLabel={`${label}. ${t("syncNow")}`}
      style={[styles.wrap, { backgroundColor: background, borderColor: tone }]}
    >
      {sync.syncing ? <ActivityIndicator color={tone} size="small" /> : <View style={[styles.dot, { backgroundColor: tone }]} />}
      <Text style={[styles.label, { color: tone }]} numberOfLines={1}>
        {label}
      </Text>
      {sync.online && sync.pending > 0 && !sync.syncing ? (
        <Text style={[styles.action, { color: tone }]}>{t("syncNow")}</Text>
      ) : null}
    </Pressable>
  );
}

const styles = StyleSheet.create({
  wrap: {
    minHeight: TOUCH_TARGET,
    borderWidth: 1,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    flexDirection: "row",
    alignItems: "center",
    gap: spacing.sm,
    marginBottom: spacing.md,
  },
  dot: { width: 10, height: 10, borderRadius: 5 },
  label: { flex: 1, fontSize: fontSize.caption, fontWeight: "600" },
  action: { fontSize: fontSize.caption, fontWeight: "700", textDecorationLine: "underline" },
});
