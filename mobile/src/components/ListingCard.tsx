import { Image } from "expo-image";
import React from "react";
import { StyleSheet, Text, View } from "react-native";

import type { Listing } from "../api/types";
import { formatDate, formatNaira, formatQuantity, statusTone, titleCase } from "../lib/format";
import { useSettings } from "../settings/SettingsProvider";
import { colors, fontSize, radius, spacing } from "../theme/tokens";
import { Badge, Card } from "./ui";

export function ListingCard({ listing, onPress }: { listing: Listing; onPress: () => void }) {
  const { t, lowDataMode } = useSettings();
  const photo = listing.primary_photo_url ?? listing.photos?.[0]?.url ?? null;
  const priceLabel =
    listing.unit_price === null || listing.unit_price === undefined
      ? t("notes")
      : `${formatNaira(listing.unit_price)} ${t("perUnit", { unit: listing.unit })}`;

  return (
    <Card onPress={onPress} accessibilityLabel={`${listing.crop_name} listing ${listing.reference}`}>
      <View style={styles.row}>
        {photo && !lowDataMode ? (
          <Image source={{ uri: photo }} style={styles.thumb} contentFit="cover" transition={150} />
        ) : (
          <View style={[styles.thumb, styles.thumbPlaceholder]}>
            <Text style={styles.thumbLetter}>{listing.crop_name.slice(0, 1).toUpperCase()}</Text>
          </View>
        )}
        <View style={styles.body}>
          <View style={styles.titleRow}>
            <Text style={styles.title} numberOfLines={1}>
              {listing.crop_name}
              {listing.crop_variety ? ` · ${listing.crop_variety}` : ""}
            </Text>
            <Badge label={titleCase(listing.status)} tone={statusTone(listing.status)} />
          </View>
          <Text style={styles.price}>{priceLabel}</Text>
          <Text style={styles.meta}>
            {formatQuantity(listing.quantity, listing.unit)} {t("available").toLocaleLowerCase()}
            {listing.quality_grade ? ` · ${t("grade")} ${listing.quality_grade}` : ""}
          </Text>
          <Text style={styles.meta}>
            {[listing.lga, listing.state].filter(Boolean).join(", ") || t("location")}
            {listing.distance_km !== null && listing.distance_km !== undefined ? ` · ${listing.distance_km} km` : ""}
          </Text>
          {listing.available_from ? (
            <Text style={styles.meta}>
              {t("availableFrom")} {formatDate(listing.available_from)}
            </Text>
          ) : null}
        </View>
      </View>
    </Card>
  );
}

const styles = StyleSheet.create({
  row: { flexDirection: "row", gap: spacing.md },
  thumb: { width: 64, height: 64, borderRadius: radius.md, backgroundColor: colors.surfaceSunken },
  thumbPlaceholder: { alignItems: "center", justifyContent: "center" },
  thumbLetter: { fontSize: fontSize.title, fontWeight: "700", color: colors.forest600 },
  body: { flex: 1, gap: 2 },
  titleRow: { flexDirection: "row", alignItems: "center", gap: spacing.sm },
  title: { flex: 1, fontSize: fontSize.bodyLarge, fontWeight: "700", color: colors.ink },
  price: { fontSize: fontSize.body, fontWeight: "600", color: colors.forest700 },
  meta: { fontSize: fontSize.caption, color: colors.muted },
});
