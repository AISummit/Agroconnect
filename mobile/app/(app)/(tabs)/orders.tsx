import { useRouter } from "expo-router";
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import { ordersApi } from "../../../src/api/endpoints";
import { Badge, Card, KeyValue, Screen, SectionTitle, StateView } from "../../../src/components/ui";
import { SyncIndicator } from "../../../src/components/SyncIndicator";
import { useAsyncData } from "../../../src/hooks/useAsyncData";
import { formatDate, formatNaira, statusTone, titleCase } from "../../../src/lib/format";
import { useSettings } from "../../../src/settings/SettingsProvider";
import { colors, fontSize, spacing } from "../../../src/theme/tokens";

export default function OrdersScreen() {
  const { t } = useSettings();
  const router = useRouter();
  const { data, loading, error, reload } = useAsyncData(() => ordersApi.list({ per_page: 30 }), []);

  return (
    <Screen refreshing={loading} onRefresh={reload}>
      <Text style={styles.heading}>{t("ordersTitle")}</Text>
      <SyncIndicator />
      <StateView
        loading={loading && !data}
        error={error}
        empty={(data?.items.length ?? 0) === 0}
        emptyMessage={t("noOrders")}
        onRetry={reload}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        {data?.items.map((order) => (
          <Card
            key={order.id}
            onPress={() => router.push(`/order/${order.id}`)}
            accessibilityLabel={`Open order ${order.order_number ?? order.id}`}
          >
            <View style={styles.row}>
              <Text style={styles.title}>{order.order_number ?? order.id.slice(0, 8)}</Text>
              <Badge label={titleCase(order.status)} tone={statusTone(order.status)} />
            </View>
            <Text style={styles.crop}>
              {order.crop_name ?? "—"} · {order.quantity ?? 0} {order.unit ?? ""}
            </Text>
            <KeyValue label={t("total")} value={formatNaira(order.total_amount ?? null)} />
            <KeyValue label={t("paymentStatus")} value={titleCase(order.payment_status)} />
            <KeyValue label={t("neededBy")} value={formatDate(order.required_by ?? order.created_at ?? null)} />
            {order.farmer?.name || order.buyer?.name ? (
              <Text style={styles.meta}>
                {t("farmer")}: {order.farmer?.name ?? "—"} · {t("marketplace")}: {order.buyer?.name ?? "—"}
              </Text>
            ) : null}
          </Card>
        ))}
      </StateView>
      {data ? (
        <>
          <SectionTitle>{t("accountStatus")}</SectionTitle>
          <Text style={styles.meta}>
            {data.meta.total} {t("orders")}
          </Text>
        </>
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, marginBottom: spacing.md },
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  title: { fontSize: fontSize.bodyLarge, fontWeight: "700", color: colors.ink, flexShrink: 1 },
  crop: { fontSize: fontSize.body, color: colors.forest700, marginTop: spacing.xs, marginBottom: spacing.sm },
  meta: { fontSize: fontSize.caption, color: colors.muted, marginTop: spacing.sm },
});
