import { useEffect, useState } from "react";
import type { join } from "../room";
import { keyframe } from "../layers/patch";
import type { Element } from "../store";

type Session = ReturnType<typeof join>;
/** Longest edge asked for, px. */
const SIZE = 480;
/** The pointer has to rest this long before a picture is read. */
const REST_MS = 90;
/** The latest photo stands in for an instant up to this long after it. */
const NEAR_MS = 15 * 60_000;

/** Quarter turns that put the photo's sky at the top, from how the phone was held. */
export function turns([, , , x = 0, y = 0, z = 0, w = 1]: number[]) {
  // World height of the photo's own right and up directions.
  const right = 2 * (x * y + w * z);
  const up = 1 - 2 * (x * x + z * z);
  if (Math.abs(up) >= Math.abs(right)) return up >= 0 ? 0 : 2;
  return right >= 0 ? 3 : 1;
}

/** The photo taken last at or before `t`, not older than NEAR_MS. */
export function photoAt(elements: Element[], t: number): Element | undefined {
  let best: Element | undefined;
  let when = t - NEAR_MS;
  for (const e of elements) {
    if (e.class !== "keyframe") continue;
    const at = Date.parse(e.createdAt);
    if (at <= t && at >= when) {
      best = e;
      when = at;
    }
  }
  return best;
}

/** The room as the phone photographed it at `t`: a data URL, or null where no photo is near. */
export function usePicture(session: Session, t: number | null) {
  const [picture, setPicture] = useState<{ version: number; url: string } | null>(null);
  const photo = t === null ? undefined : photoAt(session.state.store.getState().elements, t);
  const version = photo?.version;
  const quarter = photo ? turns(photo.pose) : 0;
  useEffect(() => {
    if (version === undefined) return;
    const request = new AbortController();
    const timer = setTimeout(() => {
      void session
        .photo(version, request.signal, SIZE)
        .then(async (data) => {
          const image = await createImageBitmap(new Blob([keyframe(data).jpeg]));
          if (request.signal.aborted) return;
          const canvas = document.createElement("canvas");
          const side = quarter % 2 === 1;
          canvas.width = side ? image.height : image.width;
          canvas.height = side ? image.width : image.height;
          const context = canvas.getContext("2d");
          context?.translate(canvas.width / 2, canvas.height / 2);
          context?.rotate((quarter * Math.PI) / 2);
          context?.drawImage(image, -image.width / 2, -image.height / 2);
          image.close();
          setPicture({ version, url: canvas.toDataURL("image/jpeg", 0.8) });
        })
        // No picture: the card still says when.
        .catch(() => undefined);
    }, REST_MS);
    return () => {
      clearTimeout(timer);
      request.abort();
    };
  }, [session, version, quarter]);
  if (version === undefined) return null;
  // While the next photo loads, the last one stays: no flashing card.
  return picture?.url ?? null;
}
