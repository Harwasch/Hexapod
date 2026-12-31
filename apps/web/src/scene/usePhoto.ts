import { useEffect, useState } from "react";
import { keyframe } from "./layers/patch";
import type { join } from "./room";

export function usePhoto(
  session: ReturnType<typeof join>,
  version?: number,
  leg?: number,
  capturedMs?: number,
) {
  const [picture, setPicture] = useState<{
    src: string;
    aspect: number;
    version: number;
    leg: number;
    capturedMs?: number;
  }>();
  useEffect(() => {
    if (version === undefined || leg === undefined) return;
    const controller = new AbortController();

    void session
      .photo(version, controller.signal, 0)
      .then(async (data) => {
        if (controller.signal.aborted) return;
        const { jpeg } = keyframe(data);
        const src = URL.createObjectURL(new Blob([jpeg], { type: "image/jpeg" }));
        const next = new Image();
        next.src = src;
        try {
          await next.decode();
          if (!controller.signal.aborted) {
            setPicture({
              src,
              aspect: next.naturalWidth / next.naturalHeight,
              version,
              leg,
              capturedMs,
            });
            return;
          }
        } catch {
          // Drop a corrupt or superseded picture.
        }
        URL.revokeObjectURL(src);
      })
      .catch(() => undefined);
    return () => controller.abort();
  }, [session, version, leg, capturedMs]);
  useEffect(
    () => () => {
      if (picture) URL.revokeObjectURL(picture.src);
    },
    [picture],
  );
  return picture;
}
