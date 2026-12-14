/**
 * Sync engine: replays the outbox and reconciles drafts with the server.
 *
 * Ordering is FIFO so a listing is created before its photo upload or its later
 * edit is sent. Each pass is bounded; failures are classified:
 *
 *   network / 5xx / 429 -> keep the item, exponential backoff, retry later
 *   409 conflict        -> keep the local draft, never overwrite blindly,
 *                          surface a conflict banner (see README)
 *   4xx validation      -> keep the draft editable, stop retrying, show the error
 */
import { ApiError } from "../api/client";
import { listingsApi, notificationsApi } from "../api/endpoints";
import type { Listing, ListingCreatePayload, ListingUpdatePayload } from "../api/types";
import { flushPendingPreferences } from "../settings/pendingPreferences";
import { getCurrentUserId } from "../store/currentUser";
import { draftStore, type DraftConflict } from "../store/draftStore";
import { fingerprintPayload, outbox, type QueueItem } from "../store/outbox";

export interface SyncSnapshot {
  online: boolean;
  syncing: boolean;
  pending: number;
  conflicts: number;
  lastSyncedAt: string | null;
  lastError: string | null;
}

const MAX_ITEMS_PER_PASS = 20;
const BACKOFF_STEPS_MS = [30_000, 120_000, 600_000, 1_800_000, 3_600_000];
const RECONCILE_WINDOW_MS = 15 * 60 * 1000;

let snapshot: SyncSnapshot = {
  online: true,
  syncing: false,
  pending: 0,
  conflicts: 0,
  lastSyncedAt: null,
  lastError: null,
};

const listeners = new Set<() => void>();
let running: Promise<void> | null = null;

function emit(): void {
  for (const listener of listeners) listener();
}

function setSnapshot(patch: Partial<SyncSnapshot>): void {
  snapshot = { ...snapshot, ...patch };
  emit();
}

async function refreshCounts(): Promise<void> {
  const [items, drafts] = await Promise.all([outbox.list(), draftStore.list()]);
  setSnapshot({
    pending: items.length,
    conflicts: drafts.filter((draft) => draft.conflict !== null).length,
  });
}

function backoffFor(attempts: number): string {
  const index = Math.min(Math.max(attempts - 1, 0), BACKOFF_STEPS_MS.length - 1);
  const base = BACKOFF_STEPS_MS[index] ?? BACKOFF_STEPS_MS[BACKOFF_STEPS_MS.length - 1] ?? 60_000;
  // Jitter avoids a thundering herd when a mast comes back up for many phones.
  const jitter = Math.round(base * 0.15 * Math.random());
  return new Date(Date.now() + base + jitter).toISOString();
}

function conflictFromError(error: ApiError, draftId: string | undefined, listing: Listing | null): DraftConflict {
  const details = (error.details ?? {}) as Record<string, unknown>;
  const serverQuantity =
    typeof details.reserved_kg === "number"
      ? details.reserved_kg
      : typeof details.quantity === "number"
        ? details.quantity
        : listing?.quantity ?? null;
  return {
    detectedAt: new Date().toISOString(),
    serverCode: error.code,
    serverMessage: error.message,
    serverStatus: listing?.status ?? (typeof details.status === "string" ? details.status : null),
    serverUpdatedAt: listing?.updated_at ?? (typeof details.updated_at === "string" ? details.updated_at : null),
    serverQuantity,
    resolution: "pending",
  };
}

/**
 * A create that was in flight when the app died may or may not have reached the
 * server (POST /listings has no idempotency key). We look for a matching row in
 * the farmer's own listings created in the last 15 minutes and adopt it instead
 * of creating a duplicate.
 */
async function reconcileCreate(item: QueueItem, payload: ListingCreatePayload): Promise<Listing | null> {
  try {
    const page = await listingsApi.mine({ per_page: 20 });
    const cutoff = Date.now() - RECONCILE_WINDOW_MS;
    const description = (payload.description ?? "").trim().toLowerCase();
    return (
      page.items.find((listing) => {
        const createdAt = listing.created_at ? Date.parse(listing.created_at) : 0;
        return (
          listing.crop_id === payload.crop_id &&
          Math.abs((listing.quantity ?? 0) - payload.quantity) < 0.001 &&
          listing.unit === payload.unit &&
          (listing.unit_price ?? null) === (payload.unit_price ?? null) &&
          (listing.description ?? "").trim().toLowerCase() === description &&
          createdAt >= cutoff
        );
      }) ?? null
    );
  } catch {
    return null;
  }
}

async function uploadDraftPhoto(listingId: string, draftId: string, uri: string): Promise<void> {
  try {
    await listingsApi.uploadImage(listingId, {
      uri,
      name: `listing-${draftId}.jpg`,
      type: "image/jpeg",
    });
    await draftStore.update(draftId, { photoUri: null, lastError: null });
  } catch (error) {
    // The listing exists; the photo is retried from the queue.
    await outbox.enqueue({
      op: "listing.image",
      draftId,
      listingId,
      fileUri: uri,
      fileName: `listing-${draftId}.jpg`,
      fileType: "image/jpeg",
      idempotencyKey: `image:${draftId}:${Date.now()}`,
    });
    const message = error instanceof ApiError ? error.message : "Photo upload failed";
    await draftStore.update(draftId, { status: "local", lastError: `Listing saved; photo pending: ${message}` });
  }
}

async function processItem(item: QueueItem): Promise<void> {
  if (item.op === "listing.create") {
    const payload = item.payload as ListingCreatePayload | undefined;
    if (!payload) {
      await outbox.remove(item.id);
      return;
    }

    if (item.inFlight) {
      const existing = await reconcileCreate(item, payload);
      if (existing) {
        if (item.draftId) {
          await draftStore.markSynced(item.draftId, existing);
          const draft = await draftStore.get(item.draftId);
          if (draft?.photoUri) await uploadDraftPhoto(existing.id, item.draftId, draft.photoUri);
        }
        await outbox.remove(item.id);
        return;
      }
    }

    await outbox.update(item.id, { inFlight: true, attempts: item.attempts + 1 });
    try {
      const listing = await listingsApi.create(payload, item.idempotencyKey);
      if (item.draftId) {
        await draftStore.markSynced(item.draftId, listing);
        await outbox.remove(item.id);
        const draft = await draftStore.get(item.draftId);
        if (draft?.photoUri) await uploadDraftPhoto(listing.id, item.draftId, draft.photoUri);
        return;
      }
      await outbox.remove(item.id);
      return;
    } catch (error) {
      await handleFailure(item, error, null);
    }
    return;
  }

  if (item.op === "listing.update") {
    const draft = item.draftId ? await draftStore.get(item.draftId) : null;
    const listingId = item.listingId ?? draft?.serverId;
    const payload = item.payload as ListingUpdatePayload | undefined;
    if (!listingId || !payload) {
      await outbox.remove(item.id);
      if (draft) await draftStore.markError(draft.id, "This draft has no server listing to update.");
      return;
    }

    try {
      // Optimistic concurrency: compare our base with the server copy first. The
      // PATCH endpoint applies unconditionally, so this read is what protects a
      // farmer's offline edit from silently overwriting a newer server state.
      let server: Listing | null = null;
      try {
        server = await listingsApi.get(listingId);
      } catch (error) {
        if (error instanceof ApiError && error.status === 404) {
          if (draft) await draftStore.markError(draft.id, "The listing was deleted on the server.");
          await outbox.remove(item.id);
          return;
        }
        throw error;
      }
      if (draft?.serverUpdatedAt && server.updated_at && server.updated_at !== draft.serverUpdatedAt) {
        if (draft) await draftStore.markConflict(draft.id, conflictFromError(new ApiError({
          message: "The listing changed on the server after your last sync.",
          status: 409,
          code: "stale_update",
          details: { status: server.status, updated_at: server.updated_at },
        }), draft.id, server));
        await outbox.remove(item.id);
        return;
      }

      const listing = await listingsApi.update(listingId, payload);
      if (draft) await draftStore.markSynced(draft.id, listing);
      await outbox.remove(item.id);
      if (draft?.photoUri) await uploadDraftPhoto(listingId, draft.id, draft.photoUri);
    } catch (error) {
      const draftForConflict = draft;
      let server: Listing | null = null;
      if (error instanceof ApiError && error.isConflict) {
        try {
          server = await listingsApi.get(listingId);
        } catch {
          server = null;
        }
      }
      await handleFailure(item, error, draftForConflict, server);
    }
    return;
  }

  if (item.op === "listing.image") {
    const listingId = item.listingId;
    if (!listingId || !item.fileUri) {
      await outbox.remove(item.id);
      return;
    }
    try {
      await listingsApi.uploadImage(listingId, {
        uri: item.fileUri,
        name: item.fileName ?? `listing-${listingId}.jpg`,
        type: item.fileType ?? "image/jpeg",
      });
      if (item.draftId) await draftStore.update(item.draftId, { photoUri: null, lastError: null });
      await outbox.remove(item.id);
    } catch (error) {
      await handleFailure(item, error, null);
    }
    return;
  }

  // notification.read
  if (item.notificationId) {
    try {
      await notificationsApi.markRead(item.notificationId);
      await outbox.remove(item.id);
    } catch (error) {
      if (error instanceof ApiError && error.status === 404) {
        await outbox.remove(item.id);
        return;
      }
      await handleFailure(item, error, null);
    }
  } else {
    await outbox.remove(item.id);
  }
}

async function handleFailure(
  item: QueueItem,
  error: unknown,
  draft: Awaited<ReturnType<typeof draftStore.get>> | null,
  serverListing: Listing | null = null,
): Promise<void> {
  const attempts = item.attempts + (item.inFlight ? 0 : 1);
  const apiError =
    error instanceof ApiError ? error : new ApiError({ message: "Unexpected sync error", status: 0, code: "unknown" });

  if (apiError.isConflict) {
    if (draft) await draftStore.markConflict(draft.id, conflictFromError(apiError, draft.id, serverListing));
    await outbox.remove(item.id);
    setSnapshot({ lastError: apiError.message });
    return;
  }

  if (apiError.isRetryable) {
    await outbox.update(item.id, {
      attempts,
      inFlight: false,
      lastError: apiError.message,
      nextAttemptAt: backoffFor(attempts),
    });
    if (draft) await draftStore.update(draft.id, { status: "queued", lastError: apiError.message });
    setSnapshot({ lastError: apiError.message });
    return;
  }

  // Validation/permission failure: retrying the identical payload cannot help.
  await outbox.remove(item.id);
  if (draft) await draftStore.markError(draft.id, apiError.message);
  setSnapshot({ lastError: apiError.message });
}

export async function runSync(reason = "manual"): Promise<void> {
  if (running) return running;
  if (!snapshot.online) {
    await refreshCounts();
    return;
  }

  running = (async () => {
    setSnapshot({ syncing: true, lastError: null });
    try {
      await flushPendingPreferences();
      const me = getCurrentUserId();
      const items = [...(await outbox.list())]
        // Another account's queued work waits for that account to sign in again.
        .filter((item) => !item.ownerId || !me || item.ownerId === me)
        .sort((a, b) => a.createdAt.localeCompare(b.createdAt));
      const now = Date.now();
      let processed = 0;
      for (const item of items) {
        if (processed >= MAX_ITEMS_PER_PASS) break;
        if (Date.parse(item.nextAttemptAt) > now) continue;
        processed += 1;
        await processItem(item);
        // Stop the pass on the first retryable failure so later items keep order.
        const current = (await outbox.list()).find((queued) => queued.id === item.id);
        if (current && Date.parse(current.nextAttemptAt) > Date.now()) break;
      }
      setSnapshot({ lastSyncedAt: new Date().toISOString(), lastError: snapshot.lastError });
    } finally {
      await refreshCounts();
      setSnapshot({ syncing: false });
      if (__DEV__) {
        // eslint-disable-next-line no-console
        console.log(`[sync] pass finished (${reason}) pending=${snapshot.pending} conflicts=${snapshot.conflicts}`);
      }
    }
  })();

  try {
    await running;
  } finally {
    running = null;
  }
}

export const syncEngine = {
  subscribe(listener: () => void): () => void {
    listeners.add(listener);
    void refreshCounts();
    return () => listeners.delete(listener);
  },
  getSnapshot(): SyncSnapshot {
    return snapshot;
  },
  setOnline(online: boolean): void {
    const cameBack = online && !snapshot.online;
    setSnapshot({ online });
    if (cameBack) void runSync("reconnect");
  },
  async init(): Promise<void> {
    await refreshCounts();
  },
  runSync,
};
