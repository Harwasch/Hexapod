/** Who this page may act as, and for which place.
 *
 * - A phone that read a code: `/scan#<place>/<key>/<app code>`. The key joins that one place
 *   as a camera, for two hours. It is taken out of the address at once, so a screenshot or a
 *   shared link doesn't carry it. The third part is for the iPhone app, which opens this same
 *   address where it is installed.
 * - Someone signed in, from their own place: `/camera#<place>`. The page has no key, so it
 *   picks up their sign-in first (`knownPlace`): that lives in memory and each page starts
 *   without it.
 * - Anyone at `/scan` with nothing after it: `openPlace` makes them a place to scan into.
 */
import { restore } from "@/scene/account";
import {
  accountHeaders,
  cameraPath,
  failure,
  opening,
  placeHeaders,
  readPlace,
  SceneError,
  sceneHeaders,
} from "@/scene/api";
import { startGuest } from "@/scene/guest";
import { pairing, PairingError } from "@/scene/pairing";

const KEY = "worldops.camera.key:";
const PREFIX = "wo_pk_";
/** The sign-in service gets this long to say who is here. A visitor doesn't wait for it. */
const RESTORE_MS = 4000;
/** Someone at their own place does wait: without it the server can only say no. */
const SIGNED_IN_MS = 20_000;

export interface Access {
  placeId: string;
  key: string | null;
}

export function readAccess(hash: string, storage: Pick<Storage, "getItem" | "setItem">): Access {
  const [place = "", given = ""] = decodeURIComponent(hash.replace(/^#/, "")).split("/");
  try {
    if (given.startsWith(PREFIX)) storage.setItem(KEY + place, given);
    return { placeId: place, key: given || storage.getItem(KEY + place) };
  } catch {
    return { placeId: place, key: given || null };
  }
}

/** The place's id stays in the address, so a reload comes back to it. */
function settle(access: Access) {
  history.replaceState(null, "", "#" + encodeURIComponent(access.placeId));
}

export function takeAccess(): Access {
  const access = readAccess(location.hash, sessionStorage);
  if (location.hash.includes(PREFIX)) settle(access);
  return access;
}

export function accessHeaders(access: Access): Record<string, string> {
  if (import.meta.env.VITE_ORGANIZATIONS === "true" && !access.key)
    return placeHeaders(access.placeId);
  return access.key ? { Authorization: "Bearer " + access.key } : sceneHeaders();
}

const signedIn = () => "Authorization" in accountHeaders();
let restored: Promise<unknown> | undefined;

/** The place the address names. Without a key it opens for whoever is signed in here, so that
 * is found out first. Rejects with Error("token") when nobody is, and with Error("offline")
 * when nobody could say. */
export async function knownPlace(access: Access, signal: AbortSignal): Promise<Access> {
  if (import.meta.env.VITE_ORGANIZATIONS === "true" && !access.key && signedIn())
    return cameraAccess(access, signal);
  if (access.key || signedIn()) return access;
  let timer = 0;
  try {
    await Promise.race([
      restore(),
      new Promise((_, reject) => {
        timer = window.setTimeout(() => reject(Error("Sign-in timed out")), SIGNED_IN_MS);
      }),
    ]);
  } catch (reason) {
    signal.throwIfAborted();
    throw Error("offline", { cause: reason });
  } finally {
    window.clearTimeout(timer);
  }
  signal.throwIfAborted();
  if (!signedIn()) throw Error("token");
  if (import.meta.env.VITE_ORGANIZATIONS === "true") return cameraAccess(access, signal);
  return access;
}

async function cameraAccess(access: Access, signal: AbortSignal) {
  opening(access.placeId);
  if (accessHeaders(access)["X-Organization"]) {
    const response = await readPlace(access.placeId, cameraPath(access.placeId), signal);
    if (!response.ok) throw Error(failure(new SceneError(response.status)));
  }
  return access;
}

/** After the server refused this place's key: it ran out, or the scan was saved to an account
 * since. If that account is signed in here the place opens without the key. */
export async function withoutKey(access: Access, signal: AbortSignal): Promise<Access> {
  const own = await knownPlace({ placeId: access.placeId, key: null }, signal);
  try {
    sessionStorage.removeItem(KEY + access.placeId);
  } catch {
    // Private mode kept no key.
  }
  return own;
}

/** A new place: this person's own when they are signed in, else a visitor's. Rejects with
 * Error("token") when it takes a sign-in: visitors are switched off, or had their day's share. */
export async function openPlace(signal: AbortSignal): Promise<Access> {
  await (restored ??= Promise.race([
    restore().catch(() => false),
    new Promise((resolve) => setTimeout(resolve, RESTORE_MS)),
  ]));
  signal.throwIfAborted();
  let access: Access;
  try {
    if (signedIn()) {
      const day = new Date().toLocaleDateString(undefined, { day: "numeric", month: "short" });
      access = { placeId: (await pairing.create("Scan " + day)).placeId, key: null };
    } else {
      const guest = await startGuest(signal);
      access = { placeId: guest.placeId, key: guest.key };
      readAccess("#" + guest.placeId + "/" + guest.key, sessionStorage);
    }
  } catch (reason) {
    const status =
      reason instanceof SceneError || reason instanceof PairingError ? reason.status : 0;
    throw Error([401, 403, 404, 429].includes(status) ? "token" : "offline", { cause: reason });
  }
  signal.throwIfAborted();
  settle(access);
  return access;
}

/** A phone or tablet, which can walk around with its camera. Everything else shows the code. */
export function handheld(
  media: (query: string) => { matches: boolean } = (query) => matchMedia(query),
  touches = navigator.maxTouchPoints,
): boolean {
  return touches > 0 && media("(pointer: coarse)").matches;
}
