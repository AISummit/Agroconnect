import React from "react";
import { StyleSheet, Text } from "react-native";

import { demandApi } from "../../src/api/endpoints";
import { Badge, Card, KeyValue, Screen, StateView } from "../../src/components/ui";
import { SyncIndicator } from "../../src/components/SyncIndicator";
import { useAsyncData } from "../../src/hooks/useAsyncData";
import { formatDate, formatNaira, formatQuantity, statusTone, titleCase } from "../../src/lib/format";
import { useSettings } from "../../src/settings/SettingsProvider";
import { colors, fontSize, spacing } from "../../src/theme/tokens";

export default function DemandScreen() {
  const { t } = useSettings();
  const { data, loading, error, reload } = useAsyncData(() => demandApi.list({ per_page: 30 }), []);

  return (
    <Screen refreshing={loading} onRefresh={reload}>
      <Text style={styles.heading}>{t("demandRequests")}</Text>
      <SyncIndicator />
      <StateView
        loading={loading && !data}
        error={error}
        empty={(data?.items.length ?? 0) === 0}
        emptyMessage={t("noDemand")}
        onRetry={reload}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        {data?.items.map((demand) => (
          <Card key={demand.id}>
            <Text style={styles.title}>
              {demand.crop_name} {demand.crop_variety ? `· ${demand.crop_variety}` : ""}
            </Text>
            <Text style={styles.qty}>{formatQuantity(demand.quantity, demand.unit)}</Text>
            <Value label={t("budget")} value={formatNaira(demand.max_unit_price ?? demand.budget_max ?? null)} />
            <KeyValue label={t("neededBy")} value={formatDate(demand.required_by ?? null)} />
            <KeyValue label={t("location")} value={[demand.lga, demand.state].filter(Boolean).join(", ") || "—"} />
            <KeyValue label={t("farmer")} value={demand.buyer_name ?? "—"} />
            <Badge label={titleCase(demand.status)} tone={statusTone(demand.status)} />
          </Card>
        ))}
      </StateView>
    </Screen>
  );
}

function Value({ label, value }: { label: string; value: string }) {
  return <KeyValue label={label} value={value} />;
}

const styles = StyleSheet.create({
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, marginBottom: spacing.md },
  title: { fontSize: fontSize.bodyLarge, fontWeight: "700", color: colors.ink },
  qty: { fontSize: fontSize.body, color: colors.forest700, marginTop: spacing.xs, marginBottom: spacing.sm },
});
