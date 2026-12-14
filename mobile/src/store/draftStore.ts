/**
 * Offline draft store for produce listings (AsyncStorage-backed).
 *
 * A draft is the farmer's copy of a listing form. It survives app restarts,
 * failed uploads and dead batteries. The server row is only ever created from a
 * draft, and a draft keeps its own `serverId` + `serverUpdatedAt` so the app can
 * detect that the server copy moved on (see README "Conflict policy").
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import { useSyncExternalStore } from "react";

import type { Listing } from "../api/types";
import { getCurrentUserId } from "./currentUser";
import { makeId } from "./ids";

const DRAFTS_KEY = "agroconnect.drafts.v1";

export type DraftStatus = "local" | "queued" | "syncing" | "error";

export interface ListingDraftForm {
  cropId: string;
  cropName: string;
  variety: string;
  quantity: string;
  unit: string;
  grade: string;
  unitPrice: string;
  harvestDate: string;
  availableFrom: string;
  availableUntil: string;
  notes: string;
  latitude: number | null;
  longitude: number | null;
  state: string;
  lga: string;
  publish: boolean;
}

export interface DraftConflict {
  detectedAt: string;
  serverCode: string;
  serverMessage: string;
  serverStatus: string | null;
  serverUpdatedAt: string | null;
  serverQuantity: number | null;
  resolution: "pending" | "keep_local";
}

export interface DraftListing {
  id: string;
  /** User who created the draft; null for drafts made before this field existed. */
  ownerId?: string | null;
  createdAt: string;
  updatedAt: string;
  form: ListingDraftForm;
  /** Local (compressed) photo, uploaded after the listing row exists. */
  photoUri: string | null;
  serverId: string | null;
  serverUpdatedAt: string | null;
  status: DraftStatus;
  lastError: string | null;
  attempts: number;
  conflict: DraftConflict | null;
}

export const EMPTY_FORM: ListingDraftForm = {
  cropId: "",
  cropName: "",
  variety: "",
  quantity: "",
  unit: "kg",
  grade: "",
  unitPrice: "",
  harvestDate: "",
  availableFrom: "",
  availableUntil: "",
  notes: "",
  latitude: null,
  longitude: null,
  state: "",
  lga: "",
  publish: true,
};

type Listener = () => void;

let cache: DraftListing[] = [];
let hydrated = false;
let hydration: Promise<void> | null = null;
const listeners = new Set<Listener>();

function emit(): void {
  for (const listener of listeners) listener();
}

function persist(): Promise<void> {
  return AsyncStorage.setItem(DRAFTS_KEY, JSON.stringify(cache));
}

async function hydrate(): Promise<void> {
  if (hydrated) return;
  if (!hydration) {
    hydration = (async () => {
      try {
        const raw = await AsyncStorage.getItem(DRAFTS_KEY);
        if (raw) {
          const parsed = JSON.parse(raw) as DraftListing[];
          if (Array.isArray(parsed)) cache = parsed;
        }
      } catch {
        cache = [];
      }
      hydrated = true;
      emit();
    })();
  }
  await hydration;
}

function mutate(next: DraftListing[]): void {
  cache = next;
  emit();
  void persist();
}

export const draftStore = {
  subscribe(listener: Listener): () => void {
    listeners.add(listener);
    void hydrate();
    return () => listeners.delete(listener);
  },
  getSnapshot(): DraftListing[] {
    return cache;
  },
  async list(): Promise<DraftListing[]> {
    await hydrate();
    return cache;
  },
  async get(id: string): Promise<DraftListing | null> {
    await hydrate();
    return cache.find((draft) => draft.id === id) ?? null;
  },
  async create(form: ListingDraftForm, photoUri: string | null = null): Promise<DraftListing> {
    await hydrate();
    const now = new Date().toISOString();
    const draft: DraftListing = {
      id: makeId("draft_"),
      ownerId: getCurrentUserId(),
      createdAt: now,
      updatedAt: now,
      form: { ...form },
      photoUri,
      serverId: null,
      serverUpdatedAt: null,
      status: "local",
      lastError: null,
      attempts: 0,
      conflict: null,
    };
    mutate([draft, ...cache]);
    return draft;
  },
  async update(id: string, patch: Partial<Omit<DraftListing, "id" | "createdAt">>): Promise<DraftListing | null> {
    await hydrate();
    let updated: DraftListing | null = null;
    const next = cache.map((draft) => {
      if (draft.id !== id) return draft;
      updated = {
        ...draft,
        ...patch,
        form: patch.form ? { ...patch.form } : draft.form,
        updatedAt: new Date().toISOString(),
      };
      return updated;
    });
    mutate(next);
    return updated;
  },
  async remove(id: string): Promise<void> {
    await hydrate();
    mutate(cache.filter((draft) => draft.id !== id));
  },
  /** Server accepted the create/update: adopt its identifiers. */
  async markSynced(id: string, listing: Listing): Promise<void> {
    await draftStore.update(id, {
      serverId: listing.id,
      serverUpdatedAt: listing.updated_at ?? new Date().toISOString(),
      status: "local",
      lastError: null,
      conflict: null,
      attempts: 0,
    });
  },
  async markQueued(id: string): Promise<void> {
    await draftStore.update(id, { status: "queued", lastError: null });
  },
  async markError(id: string, message: string): Promise<void> {
    await draftStore.update(id, { status: "error", lastError: message });
  },
  async markConflict(id: string, conflict: DraftConflict): Promise<void> {
    await draftStore.update(id, { conflict, status: "local", lastError: null });
  },
};

/** React binding: the component re-renders whenever any draft changes. */
export function useDrafts(): DraftListing[] {
  return useSyncExternalStore(
    (listener) => draftStore.subscribe(listener),
    () => draftStore.getSnapshot(),
    () => draftStore.getSnapshot(),
  );
}

export function draftToPayload(form: ListingDraftForm, publish: boolean) {
  const quantity = Number(form.quantity);
  const unitPrice = form.unitPrice.trim() === "" ? undefined : Number(form.unitPrice);
  return {
    crop_id: form.cropId,
    crop_variety: form.variety.trim() || undefined,
    quantity: Number.isFinite(quantity) ? quantity : 0,
    unit: form.unit || "kg",
    unit_price: unitPrice !== undefined && Number.isFinite(unitPrice) ? unitPrice : undefined,
    quality_grade: form.grade || undefined,
    harvest_date: form.harvestDate || undefined,
    available_from: form.availableFrom || undefined,
    available_until: form.availableUntil || undefined,
    description: form.notes.trim() || undefined,
    latitude: form.latitude ?? undefined,
    longitude: form.longitude ?? undefined,
    state: form.state.trim() || undefined,
    lga: form.lga.trim() || undefined,
    publish,
    source_channel: "web" as const,
  };
}
