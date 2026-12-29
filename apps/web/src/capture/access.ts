/** Who this page may act as, and for which place.
 *
 * - A phone that read a code: `/scan#<place>/<key>/<app code>`. The key joins that one place
 *   as a camera, for two hours. It is taken out of the address at once, so a screenshot or a
 *   shared link doesn't carry it. The third part is for the iPhone app, which opens this same
 *   address where it is installed.
 * - Anyone at `/scan` with nothing after it: `openPlace` makes them a place to scan into.
 */
import { restore } from "@/scene/account";
import { accountHeaders, SceneError, sceneHeaders } from "@/scene/api";
import { startGuest } from "@/scene/guest";
import { pairing, PairingError } from "@/scene/pairing";

const KEY = "worldops.camera.key:";
const PREFIX = "wo_pk_";
/** The sign-in service gets this long to say who is here. A visitor doesn't wait for it. */
const RESTORE_MS = 4000;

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
  return access.key ? { Authorization: "Bearer " + access.key } : sceneHeaders();
}

const signedIn = () => "Authorization" in accountHeaders();
let restored: Promise<unknown> | undefined;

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
