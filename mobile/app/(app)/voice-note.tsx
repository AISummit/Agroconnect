/**
 * Voice note → listing draft.
 *
 * The farmer speaks (or types) a note, the backend transcribes it and extracts a
 * structured draft, and the values are shown for review before they touch a
 * listing. The response is always labelled: `transcript_fallback` means the
 * platform used the supplied text, not a speech model.
 */
import { useRouter } from "expo-router";
import React, { useCallback, useEffect, useState } from "react";
import { StyleSheet, Text, View } from "react-native";

import { getFiltersMeta } from "../../src/api/metaCache";
import type { ListingFiltersMeta } from "../../src/api/types";
import { Badge, Button, Card, Chip, ChipRow, Field, KeyValue, Notice, Screen, SectionTitle } from "../../src/components/ui";
import {
  describeExtraction,
  extractionToFormPatch,
  uploadVoiceNote,
  useVoiceRecorder,
  type VoiceCaptureResponse,
} from "../../src/lib/voice";
import { draftStore, EMPTY_FORM } from "../../src/store/draftStore";
import { colors, fontSize, spacing } from "../../src/theme/tokens";

type LanguageChoice = "auto" | "en" | "yo" | "ha" | "ig";

const LANGUAGES: { key: LanguageChoice; label: string }[] = [
  { key: "auto", label: "Detect" },
  { key: "en", label: "English" },
  { key: "yo", label: "Yorùbá" },
  { key: "ha", label: "Hausa" },
  { key: "ig", label: "Igbo" },
];

export default function VoiceNoteScreen() {
  const router = useRouter();
  const recorder = useVoiceRecorder();
  const [transcript, setTranscript] = useState("");
  const [language, setLanguage] = useState<LanguageChoice>("auto");
  const [result, setResult] = useState<VoiceCaptureResponse | null>(null);
  const [busy, setBusy] = useState<"upload" | "draft" | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [meta, setMeta] = useState<ListingFiltersMeta | null>(null);

  useEffect(() => {
    void getFiltersMeta().then(setMeta);
  }, []);

  const submit = useCallback(async () => {
    setBusy("upload");
    setError(null);
    try {
      const response = await uploadVoiceNote({
        uri: recorder.uri,
        transcript: transcript || undefined,
        language: language === "auto" ? undefined : language,
      });
      setResult(response);
    } catch (uploadError) {
      setError(uploadError instanceof Error ? uploadError.message : "Could not read that note.");
    } finally {
      setBusy(null);
    }
  }, [language, recorder.uri, transcript]);

  const useInDraft = useCallback(async () => {
    const extraction = result?.extraction;
    if (!extraction) return;
    setBusy("draft");
    try {
      const cropIdFor = (cropName: string) =>
        meta?.crops.find((crop) => crop.name.toLowerCase() === cropName.toLowerCase())?.id;
      const patch = extractionToFormPatch(extraction, cropIdFor);
      const draft = await draftStore.create({ ...EMPTY_FORM, ...patch });
      router.push({ pathname: "/(app)/(tabs)/sell", params: { draftId: draft.id } });
    } catch (draftError) {
      setError(draftError instanceof Error ? draftError.message : "Could not open the draft.");
    } finally {
      setBusy(null);
    }
  }, [meta, result, router]);

  const rows = describeExtraction(result?.extraction ?? null);
  const provider = result?.transcription.provider ?? null;
  const simulated = result?.transcription.simulated ?? true;

  return (
    <Screen>
      <SectionTitle>Speak your listing</SectionTitle>
      <Text style={styles.lead}>
        Record a short note - or type it - and we will pull out the crop, quantity, price and location. Nothing is
        published until you confirm.
      </Text>

      <Card>
        <Text style={styles.timer}>{formatSeconds(recorder.seconds)}</Text>
        {recorder.state === "recording" ? (
          <Button title="Stop recording" variant="danger" onPress={() => void recorder.stop()} />
        ) : (
          <Button
            title={recorder.uri ? "Record again" : "Start recording"}
            onPress={() => {
              setResult(null);
              void recorder.start();
            }}
            accessibilityHint="Records a voice note up to 60 seconds"
          />
        )}
        {recorder.state === "recording" ? (
          <Text style={styles.helper}>Recording… tap stop when you are done (max 60s).</Text>
        ) : null}
        {recorder.uri ? <Text style={styles.helper}>Note ready to send.</Text> : null}
        {recorder.error ? <Text style={styles.error}>{recorder.error}</Text> : null}
      </Card>

      <Field
        label="Or type what you said"
        value={transcript}
        onChangeText={setTranscript}
        multiline
        placeholder="Example: I have 50 crates of tomatoes at 18,000 naira per crate in Asa, harvest tomorrow"
        helper="Used when the phone cannot record, or as a fallback transcript."
        editable={!recorder.uri}
      />

      <Text style={styles.label}>Language</Text>
      <ChipRow>
        {LANGUAGES.map((choice) => (
          <Chip
            key={choice.key}
            label={choice.label}
            selected={language === choice.key}
            onPress={() => setLanguage(choice.key)}
          />
        ))}
      </ChipRow>

      <Button
        title="Read my note"
        onPress={() => void submit()}
        loading={busy === "upload"}
        disabled={!recorder.uri && !transcript.trim()}
      />

      {error ? <Notice tone="danger" title="Could not read the note">{error}</Notice> : null}

      {result ? (
        <View>
          <SectionTitle>What we understood</SectionTitle>
          <Notice
            tone={simulated ? "warning" : "info"}
            title={simulated ? "Transcript fallback" : "Transcribed by speech model"}
          >
            {provider === "transcript_fallback"
              ? "No speech provider is configured, so the text you provided was used (labelled transcript_fallback)."
              : `Provider: ${provider ?? "unknown"}.`}
          </Notice>

          <Card>
            {result.transcription.text ? (
              <Text style={styles.transcript}>{result.transcription.text}</Text>
            ) : (
              <Text style={styles.helper}>No text could be transcribed - try typing the note instead.</Text>
            )}
          </Card>

          {rows.length > 0 ? (
            <Card>
              {rows.map((row) => (
                <KeyValue key={row.label} label={row.label} value={row.value} />
              ))}
            </Card>
          ) : null}

          {result.confirm_required ? (
            <Notice tone="warning" title="Please confirm the price">
              This note contains money and we are not fully sure of the language
              {result.extraction?.unit_price ? ` (we read ${formatMoney(result.extraction.unit_price)})` : ""}.
              Check the values before they go into your listing.
            </Notice>
          ) : result.needs_confirmation ? (
            <Notice tone="info" title="Draft only">
              Nothing has been saved yet. Check the values and continue to the listing form.
            </Notice>
          ) : null}

          {result.extraction?.missing_fields?.length ? (
            <Text style={styles.helper}>
              Still missing: {result.extraction.missing_fields.join(", ")}. Add them in the listing form.
            </Text>
          ) : null}

          {result.extraction ? (
            <>
              <Button
                title="Use this in a listing draft"
                onPress={() => void useInDraft()}
                loading={busy === "draft"}
              />
              <View style={styles.badges}>
                <Badge label={`intent: ${result.intent ?? "general"}`} tone="neutral" />
                <Badge label={simulated ? "simulated transcript" : "live transcript"} tone={simulated ? "warning" : "success"} />
              </View>
            </>
          ) : null}
        </View>
      ) : null}

      <View style={{ height: spacing.xl }} />
    </Screen>
  );
}

function formatSeconds(total: number): string {
  const minutes = Math.floor(total / 60);
  const seconds = total % 60;
  return `${minutes}:${seconds.toString().padStart(2, "0")}`;
}

function formatMoney(value: number): string {
  return `NGN ${value.toLocaleString("en-NG", { maximumFractionDigits: 2 })}`;
}

const styles = StyleSheet.create({
  lead: { color: colors.muted, fontSize: fontSize.body, marginBottom: spacing.lg },
  timer: { fontSize: 40, fontWeight: "700", color: colors.forest800, textAlign: "center", marginBottom: spacing.md },
  helper: { color: colors.muted, fontSize: fontSize.caption, marginTop: spacing.sm },
  error: { color: colors.danger, fontSize: fontSize.caption, marginTop: spacing.sm },
  label: { fontSize: fontSize.body, fontWeight: "600", color: colors.ink, marginBottom: spacing.xs },
  transcript: { fontSize: fontSize.body, color: colors.ink, lineHeight: 24 },
  badges: { flexDirection: "row", flexWrap: "wrap", gap: spacing.sm, marginTop: spacing.md },
});
