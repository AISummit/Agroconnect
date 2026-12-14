/**
 * Marketplace search against GET /listings.
 * Filters are sent by reference to the documented query params (q, crop_id,
 * state, grade, sort); results are paged with per_page=20 and appended.
 */
import { useRouter } from "expo-router";
import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Keyboard, StyleSheet, Text, TextInput, View } from "react-native";

import { listingsApi } from "../../../src/api/endpoints";
import type { Listing, ListingFiltersMeta, PageMeta } from "../../../src/api/types";
import { getFiltersMeta } from "../../../src/api/metaCache";
import { Button, Chip, ChipRow, Screen, SectionTitle, StateView } from "../../../src/components/ui";
import { ListingCard } from "../../../src/components/ListingCard";
import { SyncIndicator } from "../../../src/components/SyncIndicator";
import { useSettings } from "../../../src/settings/SettingsProvider";
import { colors, fontSize, radius, spacing } from "../../../src/theme/tokens";

const SORTS = [
  { value: "newest", key: "newest" },
  { value: "price_asc", key: "priceLowHigh" },
  { value: "price_desc", key: "priceHighLow" },
] as const;

export default function MarketplaceScreen() {
  const { t } = useSettings();
  const router = useRouter();

  const [query, setQuery] = useState("");
  const [cropId, setCropId] = useState("");
  const [state, setState] = useState("");
  const [grade, setGrade] = useState("");
  const [sort, setSort] = useState<string>("newest");
  const [showFilters, setShowFilters] = useState(false);

  const [meta, setMeta] = useState<ListingFiltersMeta | null>(null);
  const [items, setItems] = useState<Listing[]>([]);
  const [pageMeta, setPageMeta] = useState<PageMeta | null>(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const requestId = useRef(0);

  useEffect(() => {
    void getFiltersMeta().then(setMeta);
  }, []);

  const load = useCallback(
    async (targetPage: number, replace: boolean) => {
      const id = ++requestId.current;
      setLoading(true);
      setError(null);
      try {
        const result = await listingsApi.search({
          q: query.trim() || undefined,
          crop_id: cropId || undefined,
          state: state || undefined,
          grade: grade || undefined,
          sort,
          page: targetPage,
          per_page: 20,
        });
        if (id !== requestId.current) return;
        setPageMeta(result.meta);
        setPage(targetPage);
        setItems((current) => {
          if (replace) return result.items;
          const seen = new Set(current.map((item) => item.id));
          return [...current, ...result.items.filter((item) => !seen.has(item.id))];
        });
      } catch (err) {
        if (id !== requestId.current) return;
        setError(err instanceof Error ? err.message : "Could not load the marketplace.");
      } finally {
        if (id === requestId.current) setLoading(false);
      }
    },
    [cropId, grade, query, sort, state],
  );

  // Debounce typing so a 2G connection is not flooded by keystrokes.
  useEffect(() => {
    const timer = setTimeout(() => {
      void load(1, true);
    }, 450);
    return () => clearTimeout(timer);
  }, [load]);

  const crops = useMemo(() => (meta?.crops ?? []).slice(0, 12), [meta]);
  const states = useMemo(() => (meta?.states ?? []).slice(0, 10), [meta]);
  const grades = meta?.grades ?? ["A", "B", "C", "D"];
  const activeFilterCount = [cropId, state, grade].filter(Boolean).length;

  return (
    <Screen refreshing={loading && page === 1} onRefresh={() => void load(1, true)}>
      <Text style={styles.heading}>{t("marketplace")}</Text>
      <SyncIndicator />

      <View style={styles.searchRow}>
        <TextInput
          value={query}
          onChangeText={setQuery}
          placeholder={t("searchPlaceholder")}
          placeholderTextColor={colors.sand400}
          accessibilityLabel={t("searchPlaceholder")}
          returnKeyType="search"
          onSubmitEditing={() => Keyboard.dismiss()}
          style={styles.search}
        />
      </View>

      <View style={styles.toolbar}>
        <Button
          title={activeFilterCount ? `${t("filters")} (${activeFilterCount})` : t("filters")}
          variant="secondary"
          compact
          fullWidth={false}
          onPress={() => setShowFilters((value) => !value)}
        />
        {pageMeta ? (
          <Text style={styles.count}>{t("listingsFound", { count: pageMeta.total })}</Text>
        ) : null}
      </View>

      {showFilters ? (
        <View style={styles.filters}>
          <Text style={styles.filterLabel}>{t("sortBy")}</Text>
          <ChipRow>
            {SORTS.map((option) => (
              <Chip
                key={option.value}
                label={t(option.key)}
                selected={sort === option.value}
                onPress={() => setSort(option.value)}
              />
            ))}
          </ChipRow>

          <Text style={styles.filterLabel}>{t("crop")}</Text>
          <ChipRow>
            <Chip label={t("allCrops")} selected={cropId === ""} onPress={() => setCropId("")} />
            {crops.map((crop) => (
              <Chip
                key={crop.id}
                label={crop.name}
                selected={cropId === crop.id}
                onPress={() => setCropId(crop.id === cropId ? "" : crop.id)}
              />
            ))}
          </ChipRow>

          <Text style={styles.filterLabel}>{t("location")}</Text>
          <ChipRow>
            <Chip label={t("allStates")} selected={state === ""} onPress={() => setState("")} />
            {states.map((name) => (
              <Chip
                key={name}
                label={name}
                selected={state === name}
                onPress={() => setState(name === state ? "" : name)}
              />
            ))}
          </ChipRow>

          <Text style={styles.filterLabel}>{t("grade")}</Text>
          <ChipRow>
            <Chip label={t("anyGrade")} selected={grade === ""} onPress={() => setGrade("")} />
            {grades.map((value) => (
              <Chip
                key={value}
                label={`${value}${meta?.grade_labels?.[value] ? ` · ${meta.grade_labels[value]}` : ""}`}
                selected={grade === value}
                onPress={() => setGrade(value === grade ? "" : value)}
              />
            ))}
          </ChipRow>

          <Button
            title={t("clearFilters")}
            variant="ghost"
            compact
            fullWidth={false}
            onPress={() => {
              setCropId("");
              setState("");
              setGrade("");
              setSort("newest");
            }}
          />
        </View>
      ) : null}

      <SectionTitle>{t("marketplace")}</SectionTitle>
      <StateView
        loading={loading && items.length === 0}
        error={error}
        empty={!loading && items.length === 0}
        emptyMessage={t("noListings")}
        onRetry={() => void load(1, true)}
        loadingMessage={t("loading")}
        retryLabel={t("retry")}
      >
        {items.map((listing) => (
          <ListingCard key={listing.id} listing={listing} onPress={() => router.push(`/listing/${listing.id}`)} />
        ))}
      </StateView>

      {pageMeta?.has_next ? (
        <Button
          title={loading ? t("loading") : `${t("viewListing")} +`}
          variant="secondary"
          loading={loading}
          onPress={() => void load(page + 1, false)}
        />
      ) : null}
    </Screen>
  );
}

const styles = StyleSheet.create({
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, marginBottom: spacing.md },
  searchRow: { flexDirection: "row", gap: spacing.sm },
  search: {
    flex: 1,
    minHeight: 52,
    borderWidth: 1,
    borderColor: colors.line,
    borderRadius: radius.md,
    paddingHorizontal: spacing.md,
    fontSize: fontSize.body,
    color: colors.ink,
    backgroundColor: colors.white,
  },
  toolbar: { flexDirection: "row", alignItems: "center", justifyContent: "space-between", marginTop: spacing.md },
  count: { fontSize: fontSize.caption, color: colors.muted },
  filters: { marginTop: spacing.md, padding: spacing.md, backgroundColor: colors.surfaceSunken, borderRadius: radius.md },
  filterLabel: { fontSize: fontSize.body, fontWeight: "700", color: colors.ink, marginTop: spacing.sm },
});
