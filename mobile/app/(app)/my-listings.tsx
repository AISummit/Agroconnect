/**
 * My listings = server rows (GET /listings/mine) + local drafts that have not
 * reached the server yet. A draft disappears from this list only after the sync
 * engine has adopted a server id for it, so nothing "vanishes" while offline.
 */
import { useRouter } from "expo-router";
import React, { useMemo } from "react";
import { StyleSheet, Text, View } from "react-native";

import { listingsApi } from "../../src/api/endpoints";
import { useAuth } from "../../src/auth/AuthProvider";
import { Badge, Button, Card, KeyValue, Screen, SectionTitle, StateView } from "../../src/components/ui";
import { ConflictBanner } from "../../src/components/ConflictBanner";
import { SyncIndicator } from "../../src/components/SyncIndicator";
import { useAsyncData } from "../../src/hooks/useAsyncData";
import { formatNaira, formatQuantity, formatRelative, statusTone, titleCase } from "../../src/lib/format";
import { useSettings } from "../../src/settings/SettingsProvider";
import { useDrafts } from "../../src/store/draftStore";
import { colors, fontSize, spacing } from "../../src/theme/tokens";

export default function MyListingsScreen() {
  const { t } = useSettings();
  const router = useRouter();
  const drafts = useDrafts();
  const { user } = useAuth();
  const { data, loading, error, reload } = useAsyncData(() => listingsApi.mine({ per_page: 50 }), []);

  const mine = useMemo(
    () => drafts.filter((draft) => !draft.ownerId || !user || draft.ownerId === user.id),
    [drafts, user],
  );
  const localDrafts = useMemo(() => mine.filter((draft) => !draft.serverId), [mine]);
  const conflicted = useMemo(() => mine.filter((draft) => draft.conflict !== null), [mine]);

  const draftStatus = (status: string, lastError: string | null) => {
    if (status === "error") return { label: t("syncFailed"), tone: "danger" as const, hint: lastError };
    if (status === "queued" || status === "syncing") return { label: t("pendingSync"), tone: "warning" as const, hint: null };
    return { label: t("draft"), tone: "neutral" as const, hint: null };
  };

  return (
    <Screen refreshing={loading} onRefresh={reload}>
      <SyncIndicator showWhenClean />

      {localDrafts.length > 0 ? (
        <>
          <SectionTitle>{t("draft")}</SectionTitle>
          {localDrafts.map((draft) => {
            const status = draftStatus(draft.status, draft.lastError);
            return (
              <View key={draft.id}>
                <Card>
                  <View style={styles.row}>
                    <Text style={styles.title}>{draft.form.cropName || draft.form.cropId}</Text>
                    <Badge label={status.label} tone={status.tone} />
                  </View>
                  <Text style={styles.qty}>
                    {formatQuantity(Number(draft.form.quantity) || 0, draft.form.unit)}
                    {draft.form.unitPrice ? ` · ${formatNaira(Number(draft.form.unitPrice))} / ${draft.form.unit}` : ""}
                  </Text>
                  <KeyValue label={t("updateAvailable")} value={formatRelative(draft.updatedAt)} />
                  {status.hint ? <Text style={styles.error}>{status.hint}</Text> : null}
                  <View style={styles.actions}>
                    <Button
                      title={t("editListing")}
                      variant="secondary"
                      compact
                      onPress={() => router.push({ pathname: "/sell", params: { draftId: draft.id } })}
                    />
                  </View>
                </Card>
                <ConflictBanner draft={draft} onResolved={reload} />
              </View>
            );
          })}
        </>
      ) : null}

      {conflicted.length > 0 ? (
        <>
          <SectionTitle>{t("conflictTitle")}</SectionTitle>
          {conflicted.map((draft) => (
            <ConflictBanner key={`conflict-${draft.id}`} draft={draft} onResolved={reload} />
          ))}
        </>
      ) : null}

      <SectionTitle>{t("myListings")}</SectionTitle>
      <StateView
        loading={loading && !data}
        error={error}
        empty={(data?.items.length ?? 0) === 0 && localDrafts.length === 0}
        emptyMessage={t("noMyListings")}
        onRetry={reload}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        {data?.items.map((listing) => (
          <Card key={listing.id}>
            <View style={styles.row}>
              <Text style={styles.title} numberOfLines={1}>
                {listing.crop_name}
                {listing.crop_variety ? ` · ${listing.crop_variety}` : ""}
              </Text>
              <Badge label={titleCase(listing.status)} tone={statusTone(listing.status)} />
            </View>
            <Text style={styles.qty}>
              {formatQuantity(listing.quantity, listing.unit)}
              {listing.unit_price ? ` · ${formatNaira(listing.unit_price)} / ${listing.unit}` : ""}
            </Text>
            <KeyValue label={t("available")} value={formatQuantity(listing.available_kg ?? listing.quantity_kg, "kg")} />
            <KeyValue label="Ref" value={listing.reference} />
            {listing.moderation_note ? <Text style={styles.error}>{listing.moderation_note}</Text> : null}
            <View style={styles.actions}>
              <Button
                title={t("editListing")}
                variant="secondary"
                compact
                onPress={() => router.push({ pathname: "/sell", params: { listingId: listing.id } })}
              />
              <Button title={t("viewListing")} compact onPress={() => router.push(`/listing/${listing.id}`)} />
            </View>
          </Card>
        ))}
      </StateView>
    </Screen>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", gap: spacing.sm },
  title: { fontSize: fontSize.bodyLarge, fontWeight: "700", color: colors.ink, flexShrink: 1 },
  qty: { fontSize: fontSize.body, color: colors.forest700, marginTop: spacing.xs, marginBottom: spacing.sm },
  error: { fontSize: fontSize.caption, color: colors.danger, marginTop: spacing.xs },
  actions: { flexDirection: "row", gap: spacing.sm, marginTop: spacing.sm },
});
