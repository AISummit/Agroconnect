/**
 * Outbox queue: every mutation the farmer makes while offline lands here and is
 * replayed in order when the network returns.
 *
 * Items are persisted in AsyncStorage so a killed app does not lose work. Each
 * item carries its own backoff (`nextAttemptAt`) and attempt counter; retryable
 * failures (network, 5xx, 429) stay in the queue, validation failures stop and
 * surface to the user instead of looping forever.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import { useSyncExternalStore } from "react";

import type { ListingCreatePayload, ListingUpdatePayload } from "../api/types";
import { getCurrentUserId } from "./currentUser";
import { makeId } from "./ids";

const OUTBOX_KEY = "agroconnect.outbox.v1";

export type QueueOperation = "listing.create" | "listing.update" | "listing.image" | "notification.read";

export interface QueueItem {
  id: string;
  /** Account that queued the mutation; a different account must not replay it. */
  ownerId?: string | null;
  op: QueueOperation;
  draftId?: string;
  listingId?: string;
  notificationId?: string;
  payload?: ListingCreatePayload | ListingUpdatePayload;
  /** Local file to upload after the parent listing exists. */
  fileUri?: string;
  fileName?: string;
  fileType?: string;
  createdAt: string;
  attempts: number;
  lastError: string | null;
  nextAttemptAt: string;
  idempotencyKey: string;
  /** Stable hash of the create payload: used to spot a duplicate after a crash. */
  fingerprint?: string;
  /** Set before the request leaves the device; detects "maybe it worked" crashes. */
  inFlight: boolean;
}

type Listener = () => void;

let cache: QueueItem[] = [];
let hydrated = false;
let hydration: Promise<void> | null = null;
const listeners = new Set<Listener>();

function emit(): void {
  for (const listener of listeners) listener();
}

async function hydrate(): Promise<void> {
  if (hydrated) return;
  if (!hydration) {
    hydration = (async () => {
      try {
        const raw = await AsyncStorage.getItem(OUTBOX_KEY);
        if (raw) {
          const parsed = JSON.parse(raw) as QueueItem[];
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

function mutate(next: QueueItem[]): void {
  cache = next;
  emit();
  void AsyncStorage.setItem(OUTBOX_KEY, JSON.stringify(next));
}

export function fingerprintPayload(payload: ListingCreatePayload): string {
  const parts = [
    payload.crop_id,
    payload.quantity,
    payload.unit,
    payload.unit_price ?? "",
    (payload.description ?? "").trim().toLowerCase(),
    payload.available_from ?? "",
  ];
  let hash = 0;
  const text = parts.join("|");
  for (let i = 0; i < text.length; i += 1) {
    hash = (hash * 31 + text.charCodeAt(i)) | 0;
  }
  return `${hash >>> 0}`;
}

export const outbox = {
  subscribe(listener: Listener): () => void {
    listeners.add(listener);
    void hydrate();
    return () => listeners.delete(listener);
  },
  getSnapshot(): QueueItem[] {
    return cache;
  },
  async list(): Promise<QueueItem[]> {
    await hydrate();
    return cache;
  },
  async size(): Promise<number> {
    await hydrate();
    return cache.length;
  },
  async enqueue(
    item: Omit<QueueItem, "id" | "createdAt" | "attempts" | "lastError" | "nextAttemptAt" | "inFlight" | "ownerId"> & {
      ownerId?: string | null;
    },
  ): Promise<QueueItem> {
    await hydrate();
    const created: QueueItem = {
      ...item,
      ownerId: item.ownerId ?? getCurrentUserId(),
      id: makeId("q_"),
      createdAt: new Date().toISOString(),
      attempts: 0,
      lastError: null,
      nextAttemptAt: new Date().toISOString(),
      inFlight: false,
    };
    mutate([...cache, created]);
    return created;
  },
  async update(id: string, patch: Partial<Omit<QueueItem, "id" | "createdAt">>): Promise<void> {
    await hydrate();
    mutate(cache.map((item) => (item.id === id ? { ...item, ...patch } : item)));
  },
  async remove(id: string): Promise<void> {
    await hydrate();
    mutate(cache.filter((item) => item.id !== id));
  },
  /** Drop every queued mutation for a draft (e.g. after "use server copy"). */
  async removeByDraft(draftId: string): Promise<void> {
    await hydrate();
    mutate(cache.filter((item) => item.draftId !== draftId));
  },
  async clear(): Promise<void> {
    await hydrate();
    mutate([]);
  },
};

export function useOutboxCount(): number {
  return useSyncExternalStore(
    (listener) => outbox.subscribe(listener),
    () => outbox.getSnapshot().length,
    () => outbox.getSnapshot().length,
  );
}

export function useOutbox(): QueueItem[] {
  return useSyncExternalStore(
    (listener) => outbox.subscribe(listener),
    () => outbox.getSnapshot(),
    () => outbox.getSnapshot(),
  );
}
