/**
 * Create or edit a listing.
 *
 * Everything is written to the on-phone draft first. "Publish" queues a
 * listing.create (or listing.update when the draft already has a server row) in
 * the outbox, so the action succeeds with no signal and syncs later.
 */
import { useLocalSearchParams, useRouter } from "expo-router";
import React, { useEffect, useMemo, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { listingsApi } from "../../../src/api/endpoints";
import { getFiltersMeta } from "../../../src/api/metaCache";
import type { Listing, ListingFiltersMeta } from "../../../src/api/types";
import { Button, Chip, ChipRow, Field, Notice, Screen, SectionTitle } from "../../../src/components/ui";
import { ConflictBanner } from "../../../src/components/ConflictBanner";
import { SyncIndicator } from "../../../src/components/SyncIndicator";
import { captureLocation, formatCoords } from "../../../src/lib/geo";
import { compressForUpload, pickFromCamera, pickFromLibrary } from "../../../src/lib/images";
import { fieldErrors, listingFormSchema } from "../../../src/lib/validation";
import { useSettings } from "../../../src/settings/SettingsProvider";
import { EMPTY_FORM, draftStore, type DraftListing, type ListingDraftForm } from "../../../src/store/draftStore";
import { publishDraft, queueDraftUpdate } from "../../../src/sync/actions";
import { colors, fontSize, spacing } from "../../../src/theme/tokens";

const FALLBACK_UNITS = ["kg", "crate", "bag", "tonne", "litre"];

function listingToForm(listing: Listing): ListingDraftForm {
  return {
    cropId: listing.crop_id,
    cropName: listing.crop_name,
    variety: listing.crop_variety ?? "",
    quantity: String(listing.quantity ?? ""),
    unit: listing.unit ?? "kg",
    grade: listing.quality_grade ?? "",
    unitPrice: listing.unit_price === null || listing.unit_price === undefined ? "" : String(listing.unit_price),
    harvestDate: listing.harvest_date ?? "",
    availableFrom: listing.available_from ?? "",
    availableUntil: listing.available_until ?? "",
    notes: listing.description ?? "",
    latitude: listing.latitude ?? null,
    longitude: listing.longitude ?? null,
    state: listing.state ?? "",
    lga: listing.lga ?? "",
    publish: listing.status === "active",
  };
}

export default function SellScreen() {
  const { t, lowDataMode } = useSettings();
  const router = useRouter();
  const params = useLocalSearchParams<{ draftId?: string; listingId?: string }>();

  const [form, setForm] = useState<ListingDraftForm>(EMPTY_FORM);
  const [draft, setDraft] = useState<DraftListing | null>(null);
  const [meta, setMeta] = useState<ListingFiltersMeta | null>(null);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [photoUri, setPhotoUri] = useState<string | null>(null);
  const [busy, setBusy] = useState<"photo" | "gps" | "draft" | "publish" | null>(null);
  const [banner, setBanner] = useState<string | null>(null);
  const [geoLabel, setGeoLabel] = useState("");
  const [loadingSource, setLoadingSource] = useState(false);

  useEffect(() => {
    void getFiltersMeta().then(setMeta);
  }, []);

  // Open an existing draft or a copy of a server listing.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      if (params.draftId) {
        const existing = await draftStore.get(params.draftId);
        if (existing && !cancelled) {
          setDraft(existing);
          setForm(existing.form);
          setPhotoUri(existing.photoUri);
          setGeoLabel(formatCoords(existing.form.latitude, existing.form.longitude));
        }
        return;
      }
      if (params.listingId) {
        setLoadingSource(true);
        try {
          const listing = await listingsApi.get(params.listingId);
          if (cancelled) return;
          const nextForm = listingToForm(listing);
          const copy = await draftStore.create(nextForm);
          const adopted = await draftStore.update(copy.id, {
            serverId: listing.id,
            serverUpdatedAt: listing.updated_at ?? null,
            form: nextForm,
          });
          if (cancelled) return;
          setDraft(adopted);
          setForm(nextForm);
          setGeoLabel(formatCoords(nextForm.latitude, nextForm.longitude));
        } catch (error) {
          if (!cancelled) setBanner(error instanceof Error ? error.message : "Could not load that listing.");
        } finally {
          if (!cancelled) setLoadingSource(false);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [params.draftId, params.listingId]);

  const crops = useMemo(() => meta?.crops ?? [], [meta]);
  const units = useMemo(() => (meta?.units?.length ? meta.units : FALLBACK_UNITS), [meta]);
  const grades = meta?.grades ?? ["A", "B", "C", "D"];
  const selectedCrop = crops.find((crop) => crop.id === form.cropId) ?? null;

  const setField = <K extends keyof ListingDraftForm>(key: K, value: ListingDraftForm[K]) => {
    setForm((current) => ({ ...current, [key]: value }));
    if (errors[key]) setErrors((current) => ({ ...current, [key]: "" }));
  };

  const addPhoto = async (source: "camera" | "library") => {
    setBusy("photo");
    setBanner(null);
    try {
      const picked = source === "camera" ? await pickFromCamera() : await pickFromLibrary();
      if (!picked) {
        setBanner("No photo selected. Check the camera/gallery permission.");
        return;
      }
      const compressed = await compressForUpload(picked, { lowData: lowDataMode });
      setPhotoUri(compressed.uri);
      if (draft) await draftStore.update(draft.id, { photoUri: compressed.uri });
    } catch (error) {
      setBanner(error instanceof Error ? error.message : "Could not prepare that photo.");
    } finally {
      setBusy(null);
    }
  };

  const addLocation = async () => {
    setBusy("gps");
    try {
      const result = await captureLocation();
      if (result.ok) {
        setField("latitude", result.point.latitude);
        setField("longitude", result.point.longitude);
        setGeoLabel(`${formatCoords(result.point.latitude, result.point.longitude)} (±${Math.round(result.point.accuracy ?? 0)} m)`);
      } else {
        setBanner(t("locationDenied"));
      }
    } finally {
      setBusy(null);
    }
  };

  const submit = async (publish: boolean) => {
    const parsed = listingFormSchema.safeParse(form);
    if (!parsed.success) {
      setErrors(fieldErrors(parsed.error));
      setBanner(null);
      return;
    }
    setErrors({});
    setBanner(null);
    setBusy(publish ? "publish" : "draft");

    const normalized: ListingDraftForm = {
      ...form,
      ...parsed.data,
      cropName: form.cropName || selectedCrop?.name || "",
    };

    try {
      let target = draft;
      if (target) {
        target = (await draftStore.update(target.id, { form: normalized, photoUri })) ?? target;
      } else {
        target = await draftStore.create(normalized, photoUri);
      }
      setDraft(target);
      setForm(normalized);

      if (publish) {
        if (target.serverId) await queueDraftUpdate(target);
        else await publishDraft(target, true);
        setBanner(t("savedOffline"));
        router.push("/my-listings");
      } else {
        setBanner(t("draftSaved"));
      }
    } catch (error) {
      setBanner(error instanceof Error ? error.message : "Could not save this listing.");
    } finally {
      setBusy(null);
    }
  };

  return (
    <Screen refreshing={loadingSource}>
      <Text style={styles.heading}>{t("createListing")}</Text>
      <SyncIndicator />
      <Button
        title="Speak instead (voice note)"
        variant="secondary"
        onPress={() => router.push("/voice-note")}
        accessibilityHint="Record a voice note and let AgroConnect fill the listing for you"
      />

      {draft?.conflict ? <ConflictBanner draft={draft} onResolved={() => setDraft(null)} /> : null}
      {draft?.status === "error" && draft.lastError ? <Notice tone="danger">{draft.lastError}</Notice> : null}
      {banner ? <Notice tone="info">{banner}</Notice> : null}

      <SectionTitle>{t("crop")}</SectionTitle>
      <ChipRow>
        {crops.map((crop) => (
          <Chip
            key={crop.id}
            label={crop.name}
            selected={form.cropId === crop.id}
            onPress={() => {
              setField("cropId", crop.id);
              setField("cropName", crop.name);
              if (crop.default_unit) setField("unit", crop.default_unit);
            }}
          />
        ))}
      </ChipRow>
      {!crops.length ? <Text style={styles.hint}>Crop list unavailable offline — reopen once you have network.</Text> : null}
      {errors.cropId ? <Text style={styles.error}>{errors.cropId}</Text> : null}

      <Field label={t("variety")} value={form.variety} onChangeText={(value) => setField("variety", value)} error={errors.variety} />

      <View style={styles.twoCols}>
        <View style={{ flex: 1 }}>
          <Field
            label={`${t("quantity")} (${form.unit})`}
            value={form.quantity}
            onChangeText={(value) => setField("quantity", value)}
            keyboardType="decimal-pad"
            placeholder="200"
            error={errors.quantity}
            required
          />
        </View>
      </View>

      <Text style={styles.label}>{t("unit")}</Text>
      <ChipRow>
        {units.map((unit) => (
          <Chip key={unit} label={unit} selected={form.unit === unit} onPress={() => setField("unit", unit)} />
        ))}
      </ChipRow>

      <Field
        label={t("askingPrice")}
        value={form.unitPrice}
        onChangeText={(value) => setField("unitPrice", value)}
        keyboardType="decimal-pad"
        placeholder="12000"
        error={errors.unitPrice}
      />

      <Text style={styles.label}>{t("grade")}</Text>
      <ChipRow>
        {grades.map((grade) => (
          <Chip
            key={grade}
            label={`${grade}${meta?.grade_labels?.[grade] ? ` · ${meta.grade_labels[grade]}` : ""}`}
            selected={form.grade === grade}
            onPress={() => setField("grade", form.grade === grade ? "" : grade)}
          />
        ))}
      </ChipRow>

      <SectionTitle>{t("harvestDate")}</SectionTitle>
      <Field
        label={t("harvestDate")}
        value={form.harvestDate}
        onChangeText={(value) => setField("harvestDate", value)}
        placeholder="2026-03-12"
        hint={t("dateHint")}
        error={errors.harvestDate}
      />
      <Field
        label={t("availableFrom")}
        value={form.availableFrom}
        onChangeText={(value) => setField("availableFrom", value)}
        placeholder="2026-03-14"
        hint={t("dateHint")}
        error={errors.availableFrom}
      />
      <Field
        label={t("availableUntil")}
        value={form.availableUntil}
        onChangeText={(value) => setField("availableUntil", value)}
        placeholder="2026-03-30"
        hint={t("dateHint")}
        error={errors.availableUntil}
      />

      <Field
        label={t("notes")}
        value={form.notes}
        onChangeText={(value) => setField("notes", value)}
        multiline
        placeholder="Tomatoes picked this morning, sorted, packed in crates."
        error={errors.notes}
      />

      <Field
        label={`${t("location")} — state`}
        value={form.state}
        onChangeText={(value) => setField("state", value)}
        autoCapitalize="words"
        placeholder="Kwara"
      />
      <Field label="LGA" value={form.lga} onChangeText={(value) => setField("lga", value)} autoCapitalize="words" placeholder="Ilorin West" />

      <Button
        title={geoLabel ? `${t("locationCaptured")}: ${geoLabel}` : t("captureLocation")}
        variant="secondary"
        loading={busy === "gps"}
        onPress={addLocation}
      />

      <SectionTitle>{t("addPhoto")}</SectionTitle>
      <Text style={styles.hint}>{t("photoHint")}</Text>
      <View style={styles.photoRow}>
        <Button title={t("takePhoto")} variant="secondary" compact fullWidth={false} loading={busy === "photo"} onPress={() => void addPhoto("camera")} style={{ flex: 1 }} />
        <Button title={t("choosePhoto")} variant="secondary" compact fullWidth={false} onPress={() => void addPhoto("library")} style={{ flex: 1 }} />
      </View>
      {photoUri ? <Text style={styles.hint}>✓ {photoUri.split("/").pop()}</Text> : null}

      <View style={{ marginTop: spacing.lg, gap: spacing.sm }}>
        <Button
          title={busy === "publish" ? t("publishing") : t("publish")}
          loading={busy === "publish"}
          onPress={() => void submit(true)}
        />
        <Button title={t("saveDraft")} variant="secondary" loading={busy === "draft"} onPress={() => void submit(false)} />
      </View>
    </Screen>
  );
}

const styles = StyleSheet.create({
  heading: { fontSize: fontSize.heading, fontWeight: "800", color: colors.forest800, marginBottom: spacing.md },
  label: { fontSize: fontSize.body, fontWeight: "600", color: colors.ink, marginBottom: spacing.xs },
  hint: { fontSize: fontSize.caption, color: colors.muted, marginBottom: spacing.sm },
  error: { fontSize: fontSize.caption, color: colors.danger, marginBottom: spacing.sm },
  twoCols: { flexDirection: "row", gap: spacing.md },
  photoRow: { flexDirection: "row", gap: spacing.sm },
});
