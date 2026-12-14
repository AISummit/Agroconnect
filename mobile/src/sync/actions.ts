/**
 * Mutations that must survive a dead connection.
 *
 * Screens call these instead of the API directly: the change is written to the
 * draft store // outbox first (so it is instantly visible and durable), and the
 * network attempt happens after. That is the "optimistic UI" contract of the app.
 */
import { listingsApi } from "../api/endpoints";
import type { Listing, ListingUpdatePayload } from "../api/types";
import { draftStore, draftToPayload, type DraftListing } from "../store/draftStore";
import { fingerprintPayload, outbox } from "../store/outbox";
import { syncEngine } from "./syncEngine";

/** Create a draft (local only). Used by "Save draft". */
export async function saveDraftLocally(form: DraftListing["form"], photoUri: string | null): Promise<DraftListing> {
  return draftStore.create(form, photoUri);
}

/**
 * Queue a listing for creation (used by "Publish").
 * The draft is persisted before the network call, so a crash cannot lose it.
 */
export async function publishDraft(draft: DraftListing, publish = true): Promise<DraftListing> {
  const payload = draftToPayload(draft.form, publish);
  const updated = (await draftStore.update(draft.id, { status: "queued", lastError: null })) ?? draft;
  await outbox.enqueue({
    op: "listing.create",
    draftId: draft.id,
    payload,
    fingerprint: fingerprintPayload(payload),
    idempotencyKey: `${draft.id}:create`,
  });
  void syncEngine.runSync("publish");
  return updated;
}

/** Queue an edit for an existing server listing (offline-safe). */
export async function queueDraftUpdate(draft: DraftListing): Promise<DraftListing> {
  const payload = draftToPayload(draft.form, true) as ListingUpdatePayload;
  const updated = (await draftStore.update(draft.id, { status: "queued", lastError: null })) ?? draft;
  await outbox.enqueue({
    op: "listing.update",
    draftId: draft.id,
    listingId: draft.serverId ?? undefined,
    payload,
    idempotencyKey: `${draft.id}:update:${Date.now()}`,
  });
  void syncEngine.runSync("update");
  return updated;
}

/**
 * Conflict resolution A: keep the farmer's copy and overwrite the server row.
 * The current server `updated_at` is adopted as the new base, so the conflict is
 * not re-raised for the same edit.
 */
export async function resolveConflictKeepLocal(draftId: string): Promise<void> {
  const draft = await draftStore.get(draftId);
  if (!draft?.serverId) return;
  let base = draft.serverUpdatedAt;
  try {
    const server = await listingsApi.get(draft.serverId);
    base = server.updated_at ?? base;
    await draftStore.update(draft.id, { serverUpdatedAt: base, conflict: null });
  } catch {
    await draftStore.update(draft.id, { conflict: null });
  }
  const fresh = await draftStore.get(draftId);
  if (fresh) await queueDraftUpdate(fresh);
}

/**
 * Conflict resolution B: throw away the local edit and adopt the server row.
 * The server listing is fetched again so the screen shows the current truth.
 */
export async function resolveConflictUseServer(draftId: string): Promise<Listing | null> {
  const draft = await draftStore.get(draftId);
  if (!draft?.serverId) return null;
  await outbox.removeByDraft(draftId);
  try {
    const server = await listingsApi.get(draft.serverId);
    const form: DraftListing["form"] = {
      cropId: server.crop_id,
      cropName: server.crop_name,
      variety: server.crop_variety ?? "",
      quantity: String(server.quantity ?? ""),
      unit: server.unit ?? "kg",
      grade: server.quality_grade ?? "",
      unitPrice: server.unit_price === null || server.unit_price === undefined ? "" : String(server.unit_price),
      harvestDate: server.harvest_date ?? "",
      availableFrom: server.available_from ?? "",
      availableUntil: server.available_until ?? "",
      notes: server.description ?? "",
      latitude: server.latitude ?? null,
      longitude: server.longitude ?? null,
      state: server.state ?? "",
      lga: server.lga ?? "",
      publish: server.status === "active",
    };
    await draftStore.update(draftId, {
      form,
      serverUpdatedAt: server.updated_at ?? null,
      conflict: null,
      status: "local",
      lastError: null,
    });
    return server;
  } catch {
    return null;
  }
}

/** Mark a notification read, queued if the network is down. */
export async function markNotificationRead(id: string): Promise<void> {
  await outbox.enqueue({
    op: "notification.read",
    notificationId: id,
    idempotencyKey: `notification:${id}`,
  });
  void syncEngine.runSync("notification");
}
