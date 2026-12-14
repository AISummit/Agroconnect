import React, { useEffect, useState } from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";
import * as Notifications from "expo-notifications";
import { useRouter } from "expo-router";

import { notificationsApi } from "../../src/api/endpoints";
import { Button, Card, Notice, Screen, StateView } from "../../src/components/ui";
import { SyncIndicator } from "../../src/components/SyncIndicator";
import { useAsyncData } from "../../src/hooks/useAsyncData";
import { formatRelative, titleCase } from "../../src/lib/format";
import { routeForNotification } from "../../src/notifications/push";
import { useSettings } from "../../src/settings/SettingsProvider";
import { markNotificationRead } from "../../src/sync/actions";
import { colors, fontSize, spacing } from "../../src/theme/tokens";

export default function NotificationsScreen() {
  const { t } = useSettings();
  const router = useRouter();
  const { data, loading, error, reload, setData } = useAsyncData(() => notificationsApi.list({ per_page: 50 }), []);
  const [pushMessage, setPushMessage] = useState<string | null>(null);

  // A notification arriving while this screen is open refreshes the list and
  // (for a tap) navigates to the entity the backend pointed at.
  useEffect(() => {
    const received = Notifications.addNotificationReceivedListener(() => reload());
    const response = Notifications.addNotificationResponseReceivedListener((event) => {
      const payload = event.notification.request.content.data as Record<string, unknown> | undefined;
      const route = routeForNotification(payload);
      if (route) router.push(route as never);
    });
    return () => {
      received.remove();
      response.remove();
    };
  }, [reload, router]);

  const readOne = async (id: string) => {
    await markNotificationRead(id);
    setData(
      data
        ? {
            ...data,
            items: data.items.map((item) => (item.id === id ? { ...item, read_at: new Date().toISOString() } : item)),
          }
        : data,
    );
  };

  const readAll = async () => {
    try {
      await notificationsApi.markAllRead();
      setData(data ? { ...data, items: data.items.map((item) => ({ ...item, read_at: item.read_at ?? new Date().toISOString() })) } : data);
      setPushMessage(null);
    } catch {
      setPushMessage("Could not reach the server. Your unread items are unchanged.");
    }
  };

  const unread = data?.items.filter((item) => !item.read_at).length ?? 0;

  return (
    <Screen refreshing={loading} onRefresh={reload}>
      <SyncIndicator />
      {pushMessage ? <Notice tone="warning">{pushMessage}</Notice> : null}
      <View style={styles.headerRow}>
        <Text style={styles.heading}>{unread > 0 ? t("unread", { count: unread }) : t("notifications")}</Text>
        {unread > 0 ? <Button title={t("markAllRead")} variant="secondary" compact fullWidth={false} onPress={readAll} /> : null}
      </View>
      <StateView
        loading={loading && !data}
        error={error}
        empty={(data?.items.length ?? 0) === 0}
        emptyMessage={t("noNotifications")}
        onRetry={reload}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        {data?.items.map((item) => {
          const isUnread = !item.read_at;
          return (
            <Pressable key={item.id} onPress={() => void readOne(item.id)} accessibilityRole="button">
              <Card style={isUnread ? styles.unreadCard : undefined}>
                <View style={styles.titleRow}>
                  <Text style={[styles.title, isUnread && styles.unreadTitle]}>{item.title}</Text>
                  {isUnread ? <View style={styles.dot} /> : null}
                </View>
                <Text style={styles.body}>{item.body}</Text>
                <Text style={styles.meta}>
                  {titleCase(item.category)} · {formatRelative(item.created_at)}
                </Text>
              </Card>
            </Pressable>
          );
        })}
      </StateView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800 },
  headerRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm, marginBottom: spacing.md },
  titleRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  title: { fontSize: fontSize.bodyLarge, fontWeight: "600", color: colors.ink, flexShrink: 1 },
  unreadTitle: { fontWeight: "800", color: colors.forest800 },
  body: { fontSize: fontSize.body, color: colors.muted, marginTop: spacing.xs },
  meta: { fontSize: fontSize.caption, color: colors.sand400, marginTop: spacing.sm },
  unreadCard: { borderColor: colors.fresh400, backgroundColor: colors.surfaceElevated },
  dot: { width: 10, height: 10, borderRadius: 5, backgroundColor: colors.accent },
});
