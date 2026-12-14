/**
 * Voice notes: record with expo-av, upload to POST /whatsapp/voice, and turn the
 * extracted draft into listing-form values.
 *
 * Design rules
 * ------------
 * - Recording is optional: when the microphone is unavailable or permission is
 *   denied the user can still type a transcript and get the same extraction,
 *   which the backend labels `provider="transcript_fallback"`.
 * - Nothing the server extracts is treated as final. The response carries
 *   `needs_confirmation` / `confirm_required` and `applied: false`; the UI shows
 *   the values and only merges them into a draft when the user taps "use".
 * - The upload always sends the provider labels back to the UI so a simulated
 *   transcription is never shown as a live one.
 */
import { Audio } from "expo-av";
import { useCallback, useEffect, useRef, useState } from "react";

import { request, upload } from "../api/client";
import type { ListingDraftForm } from "../store/draftStore";

export interface VoiceTranscription {
  text: string;
  provider: string;
  model?: string | null;
  requested_language?: string | null;
  language?: string | null;
  language_confidence?: number | null;
  duration_seconds?: number | null;
  simulated: boolean;
  detail?: string;
}

export interface VoiceExtraction {
  text?: string;
  crop?: string | null;
  crop_alias?: string | null;
  quantity?: number | null;
  unit?: string | null;
  quantity_kg?: number | null;
  kg_per_unit?: number | null;
  unit_price?: number | null;
  price_is_per_unit?: boolean;
  total_price?: number | null;
  currency?: string;
  location?: { state?: string | null; lga?: string | null; raw?: string | null } | null;
  harvest_date?: string | null;
  language?: string | null;
  language_label?: string | null;
  language_confidence?: number | null;
  confidence?: number;
  financial_instruction?: boolean;
  needs_confirmation?: boolean;
  confirm_required?: boolean;
  confirmed?: boolean;
  applied?: boolean;
  missing_fields?: string[];
  assumptions?: string[];
}

export interface VoiceCaptureResponse {
  transcription: VoiceTranscription;
  extraction: VoiceExtraction | null;
  language?: string | null;
  language_confidence?: number | null;
  needs_confirmation: boolean;
  confirm_required: boolean;
  intent?: string | null;
  speech_to_text_provider: string;
  text_to_speech?: Record<string, unknown>;
  simulated: boolean;
  applied: boolean;
  detail?: string | null;
  conversation_id?: string | null;
}

export type RecorderState = "idle" | "recording" | "stopping" | "error";

export interface UseVoiceRecorder {
  state: RecorderState;
  seconds: number;
  uri: string | null;
  durationMs: number | null;
  error: string | null;
  start: () => Promise<void>;
  stop: () => Promise<void>;
  reset: () => void;
}

const MAX_RECORDING_MS = 60_000;

/** expo-av recorder with a hard 60 s ceiling and clean permission handling. */
export function useVoiceRecorder(): UseVoiceRecorder {
  const [state, setState] = useState<RecorderState>("idle");
  const [seconds, setSeconds] = useState(0);
  const [uri, setUri] = useState<string | null>(null);
  const [durationMs, setDurationMs] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const recordingRef = useRef<Audio.Recording | null>(null);
  const timerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const clearTimer = useCallback(() => {
    if (timerRef.current) {
      clearInterval(timerRef.current);
      timerRef.current = null;
    }
  }, []);

  const reset = useCallback(() => {
    clearTimer();
    recordingRef.current = null;
    setState("idle");
    setSeconds(0);
    setUri(null);
    setDurationMs(null);
    setError(null);
  }, [clearTimer]);

  const stop = useCallback(async () => {
    const recording = recordingRef.current;
    clearTimer();
    if (!recording) {
      setState("idle");
      return;
    }
    setState("stopping");
    try {
      await recording.stopAndUnloadAsync();
      await Audio.setAudioModeAsync({ allowsRecordingIOS: false, playsInSilentModeIOS: true });
      const localUri = recording.getURI();
      const status = await recording.getStatusAsync();
      recordingRef.current = null;
      setUri(localUri);
      setDurationMs(typeof status.durationMillis === "number" ? status.durationMillis : null);
      setState(localUri ? "stopping" : "error");
      if (!localUri) setError("The recording produced no audio file.");
    } catch (recordingError) {
      recordingRef.current = null;
      setError(recordingError instanceof Error ? recordingError.message : "Could not stop the recording.");
      setState("error");
    }
  }, [clearTimer]);

  const start = useCallback(async () => {
    setError(null);
    try {
      const permission = await Audio.requestPermissionsAsync();
      if (!permission.granted) {
        setError("Microphone permission was denied. You can type the note instead.");
        setState("error");
        return;
      }
      await Audio.setAudioModeAsync({ allowsRecordingIOS: true, playsInSilentModeIOS: true });
      const { recording } = await Audio.Recording.createAsync(Audio.RecordingOptionsPresets.HIGH_QUALITY);
      recordingRef.current = recording;
      setUri(null);
      setDurationMs(null);
      setSeconds(0);
      setState("recording");
      timerRef.current = setInterval(() => {
        setSeconds((current) => {
          const next = current + 1;
          if (next * 1000 >= MAX_RECORDING_MS) void stop();
          return next;
        });
      }, 1000);
    } catch (recordingError) {
      setError(recordingError instanceof Error ? recordingError.message : "Could not start the recorder.");
      setState("error");
    }
  }, [stop]);

  useEffect(() => clearTimer, [clearTimer]);

  return { state, seconds, uri, durationMs, error, start, stop, reset };
}

export interface VoiceUploadOptions {
  transcript?: string;
  language?: "en" | "yo" | "ha" | "ig";
  cropHint?: string;
  conversationId?: string;
  phone?: string;
}

/**
 * Upload a recorded note (or a typed transcript) and return the labelled
 * transcription plus the structured draft.
 *
 * NOTE: the API client only sends one file field, so a transcript is sent as a
 * separate form-free request path: `transcript` goes in the query string, which
 * the FastAPI endpoint accepts as a form/query value.
 */
export async function uploadVoiceNote(
  options: VoiceUploadOptions & { uri?: string | null },
): Promise<VoiceCaptureResponse> {
  const transcript = (options.transcript ?? "").trim();
  if (options.uri) {
    const query: Record<string, string | undefined> = {};
    if (options.language) query.language = options.language;
    if (options.cropHint) query.crop_hint = options.cropHint;
    if (options.conversationId) query.conversation_id = options.conversationId;
    if (options.phone) query.phone = options.phone;
    return upload<VoiceCaptureResponse>(
      "/whatsapp/voice",
      { uri: options.uri, name: "voice-note.m4a", type: "audio/m4a" },
      { field: "audio", query, timeoutMs: 90_000 },
    );
  }
  if (!transcript) {
    throw new Error("Record a note first, or type what you said.");
  }
  // Transcript-only: the endpoint accepts a JSON body as well as multipart form
  // data, so no fake file upload is needed.
  return request<VoiceCaptureResponse>("/whatsapp/voice", {
    method: "POST",
    body: {
      transcript,
      language: options.language,
      crop_hint: options.cropHint,
      conversation_id: options.conversationId,
      phone: options.phone,
    },
    timeoutMs: 45_000,
  });
}

export interface ExtractionLine {
  label: string;
  value: string;
  emphasis?: boolean;
}

function money(value: number | null | undefined, currency = "NGN"): string {
  if (value === null || value === undefined) return "—";
  return `${currency} ${value.toLocaleString("en-NG", { maximumFractionDigits: 2 })}`;
}

/** Human-readable rows for the review screen (never claims a value was applied). */
export function describeExtraction(extraction: VoiceExtraction | null): ExtractionLine[] {
  if (!extraction) return [];
  const location = extraction.location
    ? [extraction.location.lga, extraction.location.state].filter(Boolean).join(", ")
    : "—";
  return [
    { label: "Crop", value: extraction.crop ? extraction.crop : "not recognised" },
    {
      label: "Quantity",
      value:
        extraction.quantity === null || extraction.quantity === undefined
          ? "—"
          : `${extraction.quantity} ${extraction.unit ?? ""}`.trim(),
    },
    {
      label: "Weight",
      value:
        extraction.quantity_kg === null || extraction.quantity_kg === undefined
          ? "—"
          : `${extraction.quantity_kg} kg`,
    },
    { label: "Unit price", value: money(extraction.unit_price, extraction.currency), emphasis: true },
    {
      label: "Estimated total",
      value: extraction.total_price ? money(extraction.total_price, extraction.currency) : "—",
      emphasis: true,
    },
    { label: "Location", value: location || "—" },
    { label: "Harvest date", value: extraction.harvest_date ?? "—" },
    {
      label: "Language",
      value: `${extraction.language_label ?? extraction.language ?? "unknown"} (${
        extraction.language_confidence !== null && extraction.language_confidence !== undefined
          ? `${Math.round(extraction.language_confidence * 100)}% confidence`
          : "no confidence estimate"
      })`,
    },
  ];
}

/** Map an extraction onto the listing draft form (values stay editable). */
export function extractionToFormPatch(
  extraction: VoiceExtraction,
  cropIdFor: (cropName: string) => string | undefined,
): Partial<ListingDraftForm> {
  const patch: Partial<ListingDraftForm> = {};
  if (extraction.crop) {
    patch.cropName = extraction.crop;
    const cropId = cropIdFor(extraction.crop);
    if (cropId) patch.cropId = cropId;
  }
  if (extraction.quantity !== null && extraction.quantity !== undefined) {
    patch.quantity = String(extraction.quantity);
  }
  if (extraction.unit) patch.unit = extraction.unit;
  if (extraction.unit_price !== null && extraction.unit_price !== undefined) {
    patch.unitPrice = String(extraction.unit_price);
  }
  if (extraction.harvest_date) patch.harvestDate = extraction.harvest_date;
  if (extraction.location?.state) patch.state = extraction.location.state;
  if (extraction.location?.lga) patch.lga = extraction.location.lga;
  if (extraction.text) patch.notes = `Voice note: ${extraction.text}`;
  return patch;
}
