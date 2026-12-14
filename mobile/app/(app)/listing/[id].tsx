import { Image } from "expo-image";
import { useLocalSearchParams, useRouter } from "expo-router";
import React from "react";
import { Share, StyleSheet, Text, View } from "react-native";

import { listingsApi } from "../../../src/api/endpoints";
import { Badge, Button, Card, KeyValue, Screen, StateView } from "../../../src/components/ui";
import { useAsyncData } from "../../../src/hooks/useAsyncData";
import { formatDate, formatNaira, formatQuantity, statusTone, titleCase } from "../../../src/lib/format";
import { useSettings } from "../../../src/settings/SettingsProvider";
import { colors, fontSize, spacing } from "../../../src/theme/tokens";

export default function ListingDetailScreen() {
  const { id } = useLocalSearchParams<{ id: string }>();
  const { t, lowDataMode } = useSettings();
  const router = useRouter();
  const { data, loading, error, reload } = useAsyncData(() => listingsApi.get(String(id)), [id]);

  const share = async () => {
    if (!data) return;
    await Share.share({
      message: `${data.crop_name}${data.crop_variety ? ` (${data.crop_variety})` : ""} — ${formatQuantity(
        data.quantity,
        data.unit,
      )} on AgroConnect AI. Reference ${data.reference}.`,
    });
  };

  return (
    <Screen refreshing={loading} onRefresh={reload}>
      <StateView
        loading={loading && !data}
        error={error}
        onRetry={reload}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        {data ? (
          <>
            {data.primary_photo_url && !lowDataMode ? (
              <Image source={{ uri: data.primary_photo_url }} style={styles.photo} contentFit="cover" transition={200} />
            ) : null}

            <View style={styles.titleRow}>
              <Text style={styles.title}>
                {data.crop_name}
                {data.crop_variety ? ` · ${data.crop_variety}` : ""}
              </Text>
              <Badge label={titleCase(data.status)} tone={statusTone(data.status)} />
            </View>
            <Text style={styles.price}>
              {data.unit_price === null || data.unit_price === undefined
                ? "—"
                : `${formatNaira(data.unit_price)} ${t("perUnit", { unit: data.unit })}`}
            </Text>

            <Card style={{ marginTop: spacing.md }}>
              <KeyValue label={t("available")} value={formatQuantity(data.quantity, data.unit)} />
              <KeyValue label={t("grade")} value={data.quality_grade ?? "—"} />
              <KeyValue label={t("harvestDate")} value={formatDate(data.harvest_date ?? null)} />
              <KeyValue label={t("availableFrom")} value={formatDate(data.available_from ?? null)} />
              <KeyValue label={t("availableUntil")} value={formatDate(data.available_until ?? null)} />
              <KeyValue label={t("location")} value={[data.lga, data.state].filter(Boolean).join(", ") || "—"} />
              <KeyValue label="Ref" value={data.reference} />
              <KeyValue label={t("farmer")} value={data.farmer_name ?? "—"} />
              <KeyValue label={t("verified")} value={data.farmer_verified ? t("verified") : t("notVerified")} />
            </Card>

            {data.description ? (
              <Card>
                <Text style={styles.sectionLabel}>{t("notes")}</Text>
                <Text style={styles.notes}>{data.description}</Text>
              </Card>
            ) : null}

            {data.is_demo ? <Badge label="Demo data" tone="info" /> : null}

            <View style={{ gap: spacing.sm, marginTop: spacing.md }}>
              <Button title="Share listing" variant="secondary" onPress={() => void share()} />
              <Button title={t("demandRequests")} variant="ghost" onPress={() => router.push("/demand")} />
            </View>

            <Text style={styles.footnote}>
              Buyers commit through a quote or an order (POST /quotes, POST /orders). Those flows live in the web
              console today; the mobile app shows the listing and its demand.
            </Text>
          </>
        ) : null}
      </StateView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  photo: { width: "100%", height: 200, borderRadius: 16, marginBottom: spacing.md, backgroundColor: colors.surfaceSunken },
  titleRow: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  title: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, flexShrink: 1 },
  price: { fontSize: fontSize.title, fontWeight: "700", color: colors.forest700, marginTop: spacing.xs },
  sectionLabel: { fontSize: fontSize.body, fontWeight: "700", color: colors.ink, marginBottom: spacing.xs },
  notes: { fontSize: fontSize.body, color: colors.muted, lineHeight: 24 },
  footnote: { fontSize: fontSize.caption, color: colors.sand400, marginTop: spacing.lg },
});
