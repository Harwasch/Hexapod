import { guestRecording } from "@/account/choices";
/** A visitor's own scan, before any sign-in.
 *
 * The API gives an empty place and one key for it, good for a day. This browser keeps the
 * key, so the scan can still be saved after a reload or a trip to Google and back. Signing in
 * hands the place to the account (`claim`), and the key dies. Unsaved, the server erases it.
 */
import type { components } from "@twin/contracts";

import { accountReady } from "./account";
import { accountHeaders, apiBase, SceneError } from "./api";

export interface Guest {
  placeId: string;
  key: string;
  /** Epoch ms after which the server has erased the scan. */
  until: number;
  /** Set on the way to sign in: save it as soon as someone comes back signed in. */
  save?: boolean;
}

const KEY = "worldops.guest";
/** What a key read from a QR code may be worth, when the page wasn't told. */
export const DAY_MS = 86_400_000;

export function guestOf(placeId: string, now = Date.now()): Guest | null {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY) ?? "null") as Guest | null;
    return saved?.placeId === placeId && saved.until > now ? saved : null;
  } catch {
    return null;
  }
}

export function keepGuest(guest: Guest) {
  try {
    localStorage.setItem(KEY, JSON.stringify(guest));
  } catch {
    // Private mode: the scan can be saved until this page is left.
  }
}

export function forgetGuest() {
  try {
    localStorage.removeItem(KEY);
  } catch {
    // Nothing was kept.
  }
}

async function post<T>(path: string, body: unknown, headers = {}, signal?: AbortSignal) {
  const response = await fetch(apiBase + path, {
    method: "POST",
    cache: "no-store",
    signal: signal ?? null,
    headers: { "Content-Type": "application/json", ...headers },
    body: JSON.stringify(body),
  });
  if (!response.ok) throw new SceneError(response.status);
  return (await response.json()) as T;
}

/** A new empty place for this visitor. SceneError 404 or 429: visitors have to sign in. */
export async function startGuest(signal?: AbortSignal): Promise<Guest> {
  const made = await post<components["schemas"]["GuestScan"]>(
    "/guest-scans",
    {},
    await guestRecording(),
    signal,
  );
  const guest = { placeId: made.placeId, key: made.key, until: Date.parse(made.expiresAt) };
  keepGuest(guest);
  return guest;
}

/** Give the scan to whoever is signed in here. Its detailed build starts. */
export async function claimGuest(guest: Guest): Promise<void> {
  await accountReady();
  await post("/guest-scans/claim", { key: guest.key }, accountHeaders());
  forgetGuest();
}

/** Whether the key still opens the scan. A refused save alone can't say: the server answers
 * 401 for an expired sign-in as well as for a key another screen has used up. Only a clear
 * no counts, because the key is all that keeps an unsaved scan from being erased. */
export async function guestUsable(guest: Guest): Promise<boolean> {
  try {
    const { status } = await fetch(
      apiBase + "/scenes/" + encodeURIComponent(guest.placeId) + "/snapshot",
      { cache: "no-store", headers: { Authorization: "Bearer " + guest.key } },
    );
    return ![401, 403, 404].includes(status);
  } catch {
    return true;
  }
}
