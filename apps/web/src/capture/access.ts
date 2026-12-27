/** Who this page may act as: a phone that scanned the owner's code, or the owner.
 *
 * The code opens `camera.html#<place>/<key>`. The key joins that one place as a camera and
 * nothing else, for two hours. It is taken out of the address at once, so a screenshot or
 * a shared link doesn't carry it, and lasts as long as the tab.
 */
import { sceneHeaders } from "@/scene/api";

const KEY = "worldops.camera.key:";
const PREFIX = "wo_pk_";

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

export function takeAccess(): Access {
  const access = readAccess(location.hash, sessionStorage);
  if (location.hash.includes(PREFIX))
    history.replaceState(null, "", "#" + encodeURIComponent(access.placeId));
  return access;
}

export function accessHeaders(access: Access): Record<string, string> {
  return access.key ? { Authorization: "Bearer " + access.key } : sceneHeaders();
}
