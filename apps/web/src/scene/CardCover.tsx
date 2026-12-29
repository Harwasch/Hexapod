import { useEffect, useRef, useState } from "react";
import { ScanLine } from "lucide-react";
import { sceneBase, sceneHeaders } from "./api";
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

interface Picture {
  src: string;
  kind: "turn" | "still" | "photo";
}

export function CardCover({ scene, fallback }: { scene: Snapshot["scene"]; fallback?: string }) {
  const { id, version, thumbnailVersion } = scene;
  const key = thumbnailVersion ? id + ":" + String(thumbnailVersion) : "";
  const host = useRef<HTMLSpanElement>(null);
  const [picture, setPicture] = useState<Picture | null | undefined>(() => {
    if (version) return;
    const src = remembered.covers.get(key);
    return src ? { src, kind: "photo" } : key ? undefined : null;
  });
  const [modelFailed, setModelFailed] = useState(false);
  const [broken, setBroken] = useState(false);

  useEffect(() => {
    const request = cardRequest(id);
    const { signal } = request;
    async function load() {
      if (version && !modelFailed) {
        const turn = matchMedia(motion).matches;
        const revision = String(version) + (turn ? "-turn" : "-still");
        const blob = await drawOnce(request, revision, () => renderCard(id, version, turn, signal));
        if (signal.aborted) return;
        if (blob) {
          const src = URL.createObjectURL(blob);
          signal.addEventListener("abort", () => URL.revokeObjectURL(src), { once: true });
          setPicture({ src, kind: turn ? "turn" : "still" });
          return;
        }
      }
      let src = remembered.covers.get(key);
      if (key && !src) {
        const response = await fetch(sceneBase(id) + "/thumbnail/" + String(thumbnailVersion), {
          signal,
          headers: sceneHeaders(),
        });
        const photo = response.ok ? await response.blob() : null;
        if (photo && !signal.aborted) src = rememberCover(key, photo);
      }
      if (!signal.aborted) setPicture(src ? { src, kind: "photo" } : null);
    }
    const start = () => {
      void load().catch(() => {
        if (!signal.aborted) setPicture(null);
      });
    };
    if (!version || modelFailed || !host.current || typeof IntersectionObserver === "undefined") {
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
  }, [id, version, key, thumbnailVersion, modelFailed]);

  const failed = () => {
    if (picture && picture.kind !== "photo") {
      // A cache hit can still fail to decode. Give the photo its turn.
      void discardPicture(id);
      setPicture(undefined);
      setModelFailed(true);
    } else setBroken(true);
  };
  if (!broken && picture?.kind === "turn") return <Turn src={picture.src} failed={failed} />;
  const src = picture === null ? fallback : picture?.src;
  if (!broken && src)
    return (
      <img
        className={picture?.kind === "still" ? "scene-still" : undefined}
        src={src}
        alt=""
        loading="lazy"
        onError={failed}
      />
    );
  if (picture === undefined) return <span ref={host} className="scene-cover loading" />;
  return (
    <span className="scene-cover">
      <ScanLine aria-hidden />
    </span>
  );
}
