/**
 * The restoration hero as a pre-rendered film, scrubbed by scroll (tools/film/README.md).
 *
 * The stage is a sticky frame inside a tall section; native scroll is never stopped or
 * smoothed. The scroll position through the section is a runway (runway.ts) that sets a
 * target story time; the story follows it through a critically damped spring with a speed cap
 * (follower.ts). Each story time is one film frame, drawn to a 2D canvas with the overlay
 * (pins, rows) projected over it with that frame's camera, and the counters set from it.
 */
import type { LabScene, Mount } from "../boot";
import { coverCrop, type Crop, type CropRect, type FilmData, pickCrop, View } from "./camera";
import { Follower } from "./follower";
import { avifSupported, FilmMedia, lean, type Format, type Manifest, type Picture } from "./media";
import { drawOverlay, formatAcres, headlineAt, hudAt, mapAt, pinsAt, rowsAt } from "./overlay";
import { CAP, LAG, Runway } from "./runway";

/** One sample of the player's state per animation frame (QA traces, e2e). */
export interface FilmState {
  /** Wall clock, ms. */
  now: number;
  /** Runway position, screens. */
  u: number;
  /** Target and actual story time, seconds; story speed, seconds per second. */
  target: number;
  t: number;
  v: number;
  /** Frame wanted, frame drawn, chapter. */
  frame: number;
  drawn: number;
  chapter: string;
  scrollY: number;
}

declare global {
  interface Window {
    __film?: FilmState;
    __filmTrace?: FilmState[];
  }
}

/** Device pixels per CSS pixel, at most: frames are 1080 px across a phone's short side. */
const MAX_DPR = 2;

async function json<T>(url: URL): Promise<T> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${url.pathname}: HTTP ${response.status}`);
  return (await response.json()) as T;
}

export const mount: Mount = async ({ root, canvas }) => {
  const ctx = canvas.getContext("2d", { alpha: false });
  if (!ctx) throw new Error("No 2D canvas");
  const base = new URL("/film/", location.href);
  const manifest = await json<Manifest>(new URL("manifest.json", base));
  const [data, avif] = await Promise.all([
    json<FilmData>(new URL(manifest.data, base)),
    avifSupported(),
  ]);
  const runway = new Runway(manifest.chapters, manifest.fps);
  const pin = root.querySelector<HTMLElement>(".lab-pin") ?? root;
  const h1 = root.querySelector<HTMLElement>(".lab-h1");
  const pulled = root.querySelector<HTMLOutputElement>('[data-counter="removed"]');
  const acres = root.querySelector<HTMLOutputElement>('[data-counter="acres"]');
  const maxPhase = lean() ? 1 : 2;

  // Geometry: read on scroll and resize only.
  let top = 0;
  let height = 1;
  let screen = 1;
  let cssW = 1;
  let cssH = 1;
  let dpr = 1;
  let scrollY = window.scrollY;
  const measure = () => {
    top = root.getBoundingClientRect().top + window.scrollY;
    height = root.offsetHeight;
    screen = pin.offsetHeight || window.innerHeight;
    cssW = pin.clientWidth || window.innerWidth;
    cssH = screen;
    dpr = Math.min(window.devicePixelRatio || 1, MAX_DPR);
    const w = Math.round(cssW * dpr);
    const h = Math.round(cssH * dpr);
    if (canvas.width !== w || canvas.height !== h) {
      canvas.width = w;
      canvas.height = h;
      drawn = -1;
    }
  };
  const runwayAt = () => (scrollY - top) / screen;

  let media: FilmMedia | null = null;
  const useCrop = (crop: Crop) => {
    if (media?.crop === crop) return;
    media?.dispose();
    const formats = manifest.crops[crop].formats;
    const format: Format = avif && formats.avif ? "avif" : "webp";
    media = new FilmMedia(manifest, base.href, crop, format, maxPhase);
    media.onChange = () => wake();
    drawn = -1;
  };

  let drawn = -1;
  let drawnLook = "";
  measure();
  useCrop(pickCrop(cssW, cssH));
  const follower = new Follower({ lag: LAG, vmax: CAP }, runway.target(runwayAt()));
  let paused = false;
  let raf = 0;
  let last = 0;
  let fps = 60;
  let trace = false;
  let resolveReady: () => void = () => undefined;
  const ready = new Promise<void>((resolve) => (resolveReady = resolve));
  const view = new View();
  /** The middle of the work: the mean of the rows' points. */
  const work: [number, number, number] = [0, 0, 0];
  let points = 0;
  for (const row of data.rows) {
    for (let i = 0; i + 2 < row.length; i += 3) {
      work[0] += row[i] ?? 0;
      work[1] += row[i + 1] ?? 0;
      work[2] += row[i + 2] ?? 0;
      points += 1;
    }
  }
  if (points > 0) for (const i of [0, 1, 2] as const) work[i] /= points;
  const focus = { x: 0.5, y: 0.5, depth: 0 };
  const rect: CropRect = { x: 0, y: 0, w: 1, h: 1 };
  let shownH1 = -1;
  let shownHud = -1;

  const draw = (m: FilmMedia, frame: number, picture: Picture, t: number) => {
    const aspect = m.width / m.height;
    view.set(data, m.crop, frame, aspect);
    // The crop follows the robot up close and the whole work from the air.
    const r = data.robot;
    const w = mapAt(runway, t);
    const seen = view.project(
      (r[frame * 3] ?? 0) * (1 - w) + work[0] * w,
      (r[frame * 3 + 1] ?? 0) * (1 - w) + work[1] * w,
      (r[frame * 3 + 2] ?? 0) * (1 - w) + work[2] * w,
      focus,
    );
    coverCrop(aspect, cssW / cssH, seen ? focus : null, 0.18, rect);
    const iw = picture.width;
    const ih = picture.height;
    ctx.imageSmoothingQuality = "high";
    ctx.drawImage(
      picture,
      rect.x * iw,
      rect.y * ih,
      rect.w * iw,
      rect.h * ih,
      0,
      0,
      canvas.width,
      canvas.height,
    );
    drawOverlay(ctx, data, m.crop, runway, frame, t, {
      width: canvas.width,
      height: canvas.height,
      dpr,
      crop: rect,
      aspect,
    });
    const removed = String(data.pulled[frame] ?? 0);
    if (pulled && pulled.value !== removed) pulled.value = removed;
    const area = formatAcres(data.acres[frame] ?? 0);
    if (acres && acres.value !== area) acres.value = area;
  };

  const hud = (t: number) => {
    const a = Math.round(headlineAt(runway, t) * 100) / 100;
    if (a !== shownH1) {
      root.style.setProperty("--h1", String((shownH1 = a)));
      if (h1) h1.style.visibility = a > 0 ? "" : "hidden";
    }
    const b = Math.round(hudAt(runway, t) * 100) / 100;
    if (b !== shownHud) root.style.setProperty("--hud", String((shownHud = b)));
  };

  const tick = (now: number) => {
    raf = 0;
    // The first frame after the loop sat idle moves nothing: its interval is unknown, and a guess
    // could break the speed cap.
    const dt = last ? Math.min(0.1, Math.max(0, now - last) / 1000) : 0;
    if (last && now > last) fps += (1000 / (now - last) - fps) * 0.1;
    last = now;
    const u = runwayAt();
    const target = runway.target(u);
    // Out of sight below the stage: nobody sees the rest, so it is simply there.
    if (scrollY >= top + height) follower.jump(target);
    const moving = paused ? false : follower.step(dt, target);
    const t = follower.x;
    const frame = runway.frameAt(t);
    const slice = runway.slice(t);
    const m = media;
    if (m) {
      m.want(slice.index);
      const lo = slice.start;
      const hi = slice.start + slice.frames - 1;
      m.prepare(frame, follower.v, lo, hi);
      // The exact frame if it is decoded, else the nearest decoded one in the chapter.
      let show = frame;
      let picture = m.picture(frame);
      for (let d = 1; !picture && d <= hi - lo; d++) {
        if (frame - d >= lo && (picture = m.picture(frame - d))) show = frame - d;
        else if (frame + d <= hi && (picture = m.picture(frame + d))) show = frame + d;
      }
      // Redrawn only when the picture or an overlay fade changes, not every animation frame.
      const look = `${show}:${Math.round(rowsAt(runway, t) * 50)}:${Math.round(pinsAt(runway, t) * 50)}`;
      if (picture && (show !== drawn || look !== drawnLook)) {
        draw(m, show, picture, t);
        drawn = show;
        drawnLook = look;
        resolveReady();
      }
    }
    hud(t);
    const state: FilmState = {
      now,
      u,
      target,
      t,
      v: follower.v,
      frame,
      drawn,
      chapter: slice.id,
      scrollY,
    };
    window.__film = state;
    if (trace) (window.__filmTrace ??= []).push(state);
    // A frame still on its way wakes the loop when it lands (media.onChange).
    if (moving || trace || dt === 0) wake();
    else last = 0;
  };
  const wake = () => {
    if (!raf) raf = requestAnimationFrame(tick);
  };

  const onScroll = () => {
    scrollY = window.scrollY;
    wake();
  };
  const onResize = () => {
    measure();
    useCrop(pickCrop(cssW, cssH));
    scrollY = window.scrollY;
    wake();
  };
  window.addEventListener("scroll", onScroll, { passive: true });
  window.addEventListener("resize", onResize);
  if (typeof ResizeObserver !== "undefined") new ResizeObserver(onResize).observe(root);
  wake();

  const jump = (q: number, scroll: boolean) => {
    const t = Math.min(1, Math.max(0, q)) * runway.duration;
    follower.jump(t);
    if (scroll) {
      window.scrollTo({ top: top + runway.runwayAt(t) * screen, behavior: "instant" });
      scrollY = window.scrollY;
    }
    wake();
  };

  const scene: LabScene = {
    ready,
    setPaused(value) {
      paused = value;
      if (!paused) wake();
    },
    fps: () => fps,
    progress: () => follower.x / runway.duration,
    debug(command) {
      const [key, value] = command.split("=");
      if (key === "p") jump(Number(value), true);
      if (key === "q") jump(Number(value), false);
      if (key === "trace") {
        trace = value !== "off";
        window.__filmTrace = trace ? [] : window.__filmTrace;
        wake();
      }
    },
  };
  return scene;
};
