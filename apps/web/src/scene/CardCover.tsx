import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { ScanLine } from "lucide-react";
import { readPlace, sceneBase, sceneHeaders } from "./api";
import { cardRequest, discardPicture, drawOnce } from "./cardCache";
import { renderCard } from "./cardModel";
import { rememberCover, remembered } from "./remembered";
import type { Snapshot } from "./store";

const motion = "(hover: hover) and (pointer: fine) and (prefers-reduced-motion: no-preference)";

/** Walk through the sheet without a React render per pointer event. */
function Turn({ src, failed }: { src: string; failed: () => void }) {
  const image = useRef<HTMLImageElement>(null);
  useEffect(() => {
    const img = image.current;
    const card = img?.closest("a");
    if (!img || !card) return;
    const media = matchMedia(motion);
    let frame = 7;
    let target = frame;
    let tick = 0;
    const step = () => {
      frame += Math.sign(target - frame);
      img.style.transform = `translate(${-(frame % 5) * 20}%, ${(-Math.floor(frame / 5) * 100) / 3}%)`;
      tick = target === frame ? 0 : requestAnimationFrame(step);
    };
    const aim = (at: number) => {
      target = at;
      if (!tick && target !== frame) tick = requestAnimationFrame(step);
    };
    const move = (event: PointerEvent) => {
      if (!media.matches || event.pointerType !== "mouse") return;
      const rect = card.getBoundingClientRect();
      aim(Math.round(Math.max(0, Math.min(1, (event.clientX - rect.left) / rect.width)) * 14));
    };
    const reset = () => aim(7);
    const stop = () => {
      cancelAnimationFrame(tick);
      frame = target = 7;
      step();
    };
    media.addEventListener("change", stop);
    card.addEventListener("pointermove", move);
    card.addEventListener("pointerleave", reset);
    return () => {
      cancelAnimationFrame(tick);
      media.removeEventListener("change", stop);
      card.removeEventListener("pointermove", move);
      card.removeEventListener("pointerleave", reset);
    };
  }, []);
  return <img className="scene-turn" ref={image} src={src} alt="" onError={failed} />;
}

interface CoverProps {
  scene: Snapshot["scene"];
  fallback?: string;
  live: boolean | undefined;
}

interface Picture {
  model?: string;
  turn?: boolean;
  weak?: boolean;
  photo?: string;
}

export function CardCover(props: CoverProps) {
  // The picture belongs to a place across revisions, never across places.
  return <Cover key={props.scene.id} {...props} />;
}

function Cover({ scene, fallback, live: recording }: CoverProps) {
  const { id } = scene;
  const [firstThumbnail] = useState(scene.thumbnailVersion);
  const thumbnailVersion = recording ? firstThumbnail : scene.thumbnailVersion;
  const version = recording ? 0 : scene.version;
  const key = thumbnailVersion ? id + ":" + String(thumbnailVersion) : "";
  const host = useRef<HTMLSpanElement>(null);
  const [picture, setPicture] = useState<Picture | undefined>(() => {
    if (version || recording) return;
    const photo = remembered.covers.get(key);
    if (photo || !key) return { photo };
  });
  const [broken, setBroken] = useState<string>();
  const [failedVersion, setFailedVersion] = useState<number>();
  const displayed = useRef<Picture | undefined>(undefined);
  useLayoutEffect(() => {
    displayed.current = picture;
    const url = picture?.model;
    if (url) return () => URL.revokeObjectURL(url);
  }, [picture]);

  useEffect(() => {
    // Only presence can distinguish an active phone from an abandoned scan.
    if (recording === undefined) return;
    const replacing = !!(displayed.current?.model ?? displayed.current?.photo);
    if (recording && replacing && failedVersion !== version) return;
    const request = cardRequest(id);
    const { signal } = request;
    async function photo() {
      const cached = remembered.covers.get(key);
      if (!key || cached) return cached;
      const response =
        import.meta.env.VITE_ORGANIZATIONS === "true"
          ? await readPlace(id, sceneBase(id) + "/thumbnail/" + String(thumbnailVersion), signal)
          : await fetch(sceneBase(id) + "/thumbnail/" + String(thumbnailVersion), {
              signal,
              headers: sceneHeaders(),
            });
      const data = response.ok ? await response.blob() : null;
      if (data && !signal.aborted) return rememberCover(key, data);
    }
    async function load() {
      const turn = matchMedia(motion).matches;
      const image =
        (version || recording) && version !== failedVersion
          ? await drawOnce(
              request,
              version,
              turn,
              recording ? undefined : () => renderCard(id, turn, signal),
            )
          : null;
      if (signal.aborted) return;
      const src = !image || image.weak ? await photo().catch(() => undefined) : undefined;
      if (signal.aborted) return;
      const model = image ? URL.createObjectURL(image.blob) : undefined;
      // The pending URL belongs to the request until React commits it. Then
      // the picture owns it across polls, including a new recording.
      if (model)
        signal.addEventListener(
          "abort",
          () => {
            if (displayed.current?.model !== model) URL.revokeObjectURL(model);
          },
          { once: true },
        );
      const next = src ?? model;
      if (replacing && next) {
        const img = new Image();
        img.src = next;
        await img.decode?.().catch(() => undefined);
      }
      if (!signal.aborted) setPicture({ model, turn, weak: image?.weak, photo: src });
    }
    const start = () => {
      void load().catch(() => {
        if (!signal.aborted) setPicture({});
      });
    };
    if (!version || !host.current || typeof IntersectionObserver === "undefined") {
      start();
      return request.abort;
    }
    const observer = new IntersectionObserver(
      (entries) => {
        if (signal.aborted || !entries.some((e) => e.isIntersecting)) return;
        observer.disconnect();
        start();
      },
      { rootMargin: "320px" },
    );
    observer.observe(host.current);
    return () => {
      observer.disconnect();
      request.abort();
    };
  }, [id, version, key, thumbnailVersion, recording, failedVersion]);

  if (!picture) return <span ref={host} className="scene-cover loading" />;
  const photo = picture.photo ?? fallback;
  if (photo && broken !== photo && (!picture.model || picture.weak))
    return <img src={photo} alt="" loading="lazy" onError={() => setBroken(photo)} />;
  if (picture.model && failedVersion !== version) {
    const failed = () => {
      void discardPicture(id);
      setFailedVersion(version);
    };
    return picture.turn ? (
      <Turn src={picture.model} failed={failed} />
    ) : (
      <img className="scene-still" src={picture.model} alt="" onError={failed} />
    );
  }
  return (
    <span className="scene-cover">
      <ScanLine aria-hidden />
    </span>
  );
}
