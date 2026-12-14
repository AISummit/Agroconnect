/**
 * Which account owns the offline queue and the drafts.
 *
 * The demo build lets you switch accounts from the login screen, so queued work
 * must be attributed: without this, farmer A's draft would be posted with
 * farmer B's token after a logout/login on the same phone.
 */
let currentUserId: string | null = null;

export function setCurrentUserId(id: string | null): void {
  currentUserId = id;
}

export function getCurrentUserId(): string | null {
  return currentUserId;
}
