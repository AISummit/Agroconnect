/**
 * Role-aware home.
 *
 * Primary source: GET /analytics/dashboard/{role}. When that endpoint is absent
 * or forbidden (it is owned by the analytics module and may be rolled out
 * later), the screen falls back to numbers it can compute from real endpoints
 * and labels them as a fallback — it never presents estimates as live data.
 */
import { useRouter } from "expo-router";
import React from "react";
import { Pressable, StyleSheet, Text, View } from "react-native";

import { analyticsApi, demandApi, listingsApi, notificationsApi, ordersApi } from "../../../src/api/endpoints";
import type { DashboardPayload } from "../../../src/api/types";
import { Badge, Card, Notice, Screen, SectionTitle, StateView } from "../../../src/components/ui";
import { SyncIndicator } from "../../../src/components/SyncIndicator";
import { useAsyncData } from "../../../src/hooks/useAsyncData";
import { normalizeDashboard, type DashboardStat } from "../../../src/lib/dashboard";
import { formatQuantity, titleCase } from "../../../src/lib/format";
import { useAuth } from "../../../src/auth/AuthProvider";
import { useSettings } from "../../../src/settings/SettingsProvider";
import { colors, fontSize, radius, spacing, TOUCH_TARGET } from "../../../src/theme/tokens";

const SELLER_ROLES = ["farmer", "cooperative_manager"];

interface HomeData {
  role: string;
  apiStats: DashboardStat[];
  fallbackStats: DashboardStat[];
  dashboardLabel: string | null;
  unread: number;
  allFailed: boolean;
}

export default function HomeScreen() {
  const { t } = useSettings();
  const { user, role } = useAuth();
  const router = useRouter();

  const { data, loading, error, reload } = useAsyncData<HomeData>(async () => {
    const [dashboard, mine, demand, orders, unread] = await Promise.allSettled([
      analyticsApi.dashboard(role),
      listingsApi.mine({ per_page: 50 }),
      demandApi.list({ per_page: 1 }),
      ordersApi.list({ per_page: 1 }),
      notificationsApi.unreadCount(),
    ]);

    const apiPayload: DashboardPayload | null = dashboard.status === "fulfilled" ? dashboard.value : null;
    const apiStats = normalizeDashboard(apiPayload);
    const fallbackStats: DashboardStat[] = [];

    if (SELLER_ROLES.includes(role)) {
      if (mine.status === "fulfilled") {
        const active = mine.value.items.filter((listing) => listing.status === "active");
        const drafts = mine.value.items.filter((listing) => listing.status === "draft");
        const kg = active.reduce((sum, listing) => sum + (listing.quantity_kg ?? 0), 0);
        fallbackStats.push({ label: t("active"), value: String(active.length) });
        fallbackStats.push({ label: t("draft"), value: String(drafts.length) });
        fallbackStats.push({ label: t("quantity"), value: formatQuantity(Math.round(kg), "kg") });
      }
    }
    if (demand.status === "fulfilled") {
      fallbackStats.push({ label: t("demandRequests"), value: String(demand.value.meta.total) });
    }
    if (orders.status === "fulfilled") {
      fallbackStats.push({ label: t("orders"), value: String(orders.value.meta.total) });
    }
    const unreadCount = unread.status === "fulfilled" ? unread.value : 0;

    const failures = [dashboard, mine, demand, orders].filter((result) => result.status === "rejected").length;
    return {
      role,
      apiStats,
      fallbackStats,
      dashboardLabel: dashboard.status === "rejected" ? "unavailable" : null,
      unread: unreadCount,
      allFailed: failures >= 3,
    };
  }, [role]);

  const displayStats = data?.apiStats.length ? data.apiStats : data?.fallbackStats ?? [];
  const usingFallback = !data?.apiStats.length;

  const quickActions = [
    { label: t("sell"), glyph: "➕", href: "/sell" },
    { label: t("myListings"), glyph: "🧾", href: "/my-listings" },
    { label: t("demand"), glyph: "📣", href: "/demand" },
    { label: t("notifications"), glyph: "🔔", href: "/notifications" },
  ] as const;

  return (
    <Screen refreshing={loading} onRefresh={reload}>
      <View style={styles.header}>
        <View style={{ flex: 1 }}>
          <Text style={styles.greeting}>{user?.full_name ?? t("appName")}</Text>
          <View style={styles.badges}>
            <Badge label={titleCase(role)} tone="success" />
            <Badge
              label={user?.is_verified ? t("verified") : t("notVerified")}
              tone={user?.is_verified ? "success" : "warning"}
            />
          </View>
        </View>
        <Pressable
          onPress={() => router.push("/notifications")}
          accessibilityRole="button"
          accessibilityLabel={t("notifications")}
          style={styles.bell}
        >
          <Text style={{ fontSize: 22 }}>🔔</Text>
          {data && data.unread > 0 ? (
            <View style={styles.bellDot}>
              <Text style={styles.bellDotText}>{data.unread > 9 ? "9+" : data.unread}</Text>
            </View>
          ) : null}
        </Pressable>
      </View>

      <SyncIndicator />

      <Text style={styles.sectionTitle}>{t("dashboardFor", { role: titleCase(role) })}</Text>
      {usingFallback && !loading ? (
        <Notice tone={data?.allFailed ? "warning" : "info"}>
          {data?.allFailed ? "No connection — showing the last known summary." : t("fallbackDashboard")}
        </Notice>
      ) : null}

      <StateView
        loading={loading && !data}
        error={error}
        empty={!loading && displayStats.length === 0}
        emptyMessage={t("noDashboardData")}
        onRetry={reload}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        <View style={styles.grid}>
          {displayStats.map((stat, index) => (
            <Card key={`${stat.label}-${index}`} style={styles.statCard}>
              <Text style={styles.statValue} numberOfLines={1}>
                {stat.value}
              </Text>
              <Text style={styles.statLabel} numberOfLines={2}>
                {stat.label}
              </Text>
              {stat.hint ? (
                <Text style={styles.statHint} numberOfLines={2}>
                  {stat.hint}
                </Text>
              ) : null}
            </Card>
          ))}
        </View>
      </StateView>

      <SectionTitle>{t("quickActions")}</SectionTitle>
      <View style={styles.grid}>
        {quickActions.map((action) => (
          <Pressable
            key={action.href}
            onPress={() => router.push(action.href as never)}
            accessibilityRole="button"
            accessibilityLabel={action.label}
            style={({ pressed }) => [styles.action, pressed && { opacity: 0.85 }]}
          >
            <Text style={styles.actionGlyph}>{action.glyph}</Text>
            <Text style={styles.actionLabel} numberOfLines={2}>
              {action.label}
            </Text>
          </Pressable>
        ))}
      </View>

      {data?.dashboardLabel === "unavailable" ? (
        <Text style={styles.footnote}>
          {t("liveDashboard")}: GET /analytics/dashboard/{role} — not available in this build.
        </Text>
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  header: { flexDirection: "row", alignItems: "center", gap: spacing.md, marginBottom: spacing.md },
  greeting: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800 },
  badges: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.xs },
  bell: { width: TOUCH_TARGET, height: TOUCH_TARGET, alignItems: "center", justifyContent: "center" },
  bellDot: {
    position: "absolute",
    top: 2,
    right: 0,
    minWidth: 18,
    height: 18,
    borderRadius: 9,
    backgroundColor: colors.danger,
    alignItems: "center",
    justifyContent: "center",
    paddingHorizontal: 3,
  },
  bellDotText: { color: colors.white, fontSize: 11, fontWeight: "700" },
  sectionTitle: { fontSize: fontSize.title, fontWeight: "700", color: colors.forest800, marginTop: spacing.sm },
  grid: { flexDirection: "row", flexWrap: "wrap", gap: spacing.md },
  statCard: { width: "47%", marginBottom: 0, padding: spacing.md },
  statValue: { fontSize: 24, fontWeight: "800", color: colors.forest700 },
  statLabel: { fontSize: fontSize.caption, color: colors.muted, marginTop: spacing.xs },
  statHint: { fontSize: 11, color: colors.sand400, marginTop: 2 },
  action: {
    width: "47%",
    minHeight: 96,
    borderRadius: radius.lg,
    borderWidth: 1,
    borderColor: colors.line,
    backgroundColor: colors.surfaceElevated,
    alignItems: "center",
    justifyContent: "center",
    gap: spacing.xs,
    padding: spacing.md,
  },
  actionGlyph: { fontSize: 26 },
  actionLabel: { fontSize: fontSize.body, fontWeight: "600", color: colors.ink, textAlign: "center" },
  footnote: { fontSize: 11, color: colors.sand400, marginTop: spacing.lg },
});
