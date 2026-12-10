/**
 * Frame delivery: one still image per film frame (AVIF, WebP where AVIF does not decode),
 * fetched as per-chapter packs and decoded just ahead of the story, drawn to a canvas.
 *
 * Why stills and not a video seeked by currentTime: a seek is asynchronous and decodes from the
 * previous keyframe, so smooth scrubbing needs every frame a keyframe (much bigger files), and
 * iOS stops video decoding in Low Power Mode (scrolly-video's README documents both). Stills
 * are what Apple's product pages scrub (CSS-Tricks' write-up), cost one decode per frame in
 * either direction, and can arrive coarse first: a chapter's every 4th frame lands first (a
 * 6 fps sketch), then the rest fill in. AVIF decodes in Safari from iOS 16.
 *
 * Memory: a decoded 1080×1920 frame is 8 MB, so only a few are kept decoded (the frames
 * around the story's position); the rest stay as their encoded bytes (~40-60 kB each).
 */
import type { Crop } from "./camera";
import type { FilmChapter } from "./runway";

export type Format = "avif" | "webp";

export interface Pack {
  chapter: string;
  /** 0: every 4th frame, 1: the even frames between, 2: the odd ones. */
  phase: number;
  url: string;
  /** Chapter-local frame indices, in pack order. */
  frames: number[];
  sizes: number[];
}

export interface Manifest {
  version: 1;
  fps: number;
  placeholder?: boolean;
  chapters: FilmChapter[];
  /** film.json, relative to the manifest. */
  data: string;
  crops: Record<
    Crop,
    {
      width: number;
      height: number;
      formats: Partial<Record<Format, { packs: Pack[] }>>;
      bytes: Partial<Record<Format, number>>;
    }
  >;
}

/** Something drawImage takes. */
export type Picture = ImageBitmap | HTMLImageElement;

/** How many decoded frames to keep, and how far ahead (in frames) to decode. */
const KEEP = 10;
const AHEAD = 4;
const FETCHES = 2;
const DECODES = 2;

const AVIF_PROBE =
  "data:image/avif;base64,AAAAIGZ0eXBhdmlmAAAAAGF2aWZtaWYxbWlhZk1BMUIAAAD5bWV0YQAAAAAAAAAvaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAFBpY3R1cmVIYW5kbGVyAAAAAA5waXRtAAAAAAABAAAAHmlsb2MAAAAARAAAAQABAAAAAQAAASEAAAAVAAAAKGlpbmYAAAAAAAEAAAAaaW5mZQIAAAAAAQAAYXYwMUNvbG9yAAAAAGppcHJwAAAAS2lwY28AAAAUaXNwZQAAAAAAAAACAAAAAgAAABBwaXhpAAAAAAMICAgAAAAMYXYxQ4EADAAAAAATY29scm5jbHgAAgACAAIAAAAAF2lwbWEAAAAAAAAAAQABBAECgwQAAAAdbWRhdAoFGAA2wCAyDByAAABYAABAA1LtBA==";

/** Whether this browser decodes AVIF (Safari from iOS 16, Chrome, Firefox): a 2×2 image. */
export function avifSupported(): Promise<boolean> {
  return new Promise((resolve) => {
    const image = new Image();
    image.onload = () => resolve(image.width > 0);
    image.onerror = () => resolve(false);
    image.src = AVIF_PROBE;
  });
}

/** Data saver or a slow link: stop at every other frame (12 fps), half the bytes. */
export function lean(): boolean {
  const connection = (
    navigator as Navigator & {
      connection?: { saveData?: boolean; effectiveType?: string };
    }
  ).connection;
  return Boolean(connection?.saveData) || /(^|-)(2g|3g)$/.test(connection?.effectiveType ?? "");
}

async function decode(blob: Blob): Promise<Picture> {
  if (typeof createImageBitmap === "function") {
    try {
      return await createImageBitmap(blob);
    } catch {
      // Older Safari decodes AVIF in <img> but not in createImageBitmap: fall through.
    }
  }
  const url = URL.createObjectURL(blob);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    return image;
  } finally {
    // The decoded image keeps its pixels; the URL is no longer needed once decode() resolves.
    URL.revokeObjectURL(url);
  }
}

/** The frames of one crop in one format: what is fetched, what is decoded, what to draw. */
export class FilmMedia {
  /** Encoded bytes per global frame, once their pack has arrived. */
  private readonly bytes: (Blob | undefined)[];
  private readonly decoded = new Map<number, Picture>();
  private readonly decoding = new Set<number>();
  private readonly queued: Pack[] = [];
  private readonly requested = new Set<string>();
  private fetching = 0;
  private readonly type: string;
  /** Bytes fetched so far (packs). */
  fetched = 0;
  /** Called when a frame's bytes arrive or a decode finishes. */
  onChange: () => void = () => undefined;

  constructor(
    private readonly manifest: Manifest,
    private readonly base: string,
    readonly crop: Crop,
    readonly format: Format,
    private readonly maxPhase = 2,
  ) {
    const last = manifest.chapters[manifest.chapters.length - 1];
    this.bytes = new Array<Blob | undefined>(last ? last.start + last.frames : 0);
    this.type = format === "avif" ? "image/avif" : "image/webp";
  }

  get width(): number {
    return this.manifest.crops[this.crop].width;
  }
  get height(): number {
    return this.manifest.crops[this.crop].height;
  }

  private packs(chapter: string, phase: number): Pack[] {
    const set = this.manifest.crops[this.crop].formats[this.format]?.packs ?? [];
    return set.filter((p) => p.chapter === chapter && p.phase === phase);
  }

  /**
   * Loads the chapter the story is in and the next one, coarse first: both chapters' every-4th
   * frames, then the current chapter's fill, then the next chapter's.
   */
  want(chapter: number): void {
    const chapters = this.manifest.chapters;
    const here = chapters[chapter]?.id;
    const next = chapters[chapter + 1]?.id;
    const order: [string | undefined, number][] = [
      [here, 0],
      [next, 0],
      [here, 1],
      [here, 2],
      [next, 1],
      [next, 2],
    ];
    for (const [id, phase] of order) {
      if (!id || phase > this.maxPhase) continue;
      for (const pack of this.packs(id, phase)) {
        if (this.requested.has(pack.url)) continue;
        this.requested.add(pack.url);
        this.queued.push(pack);
      }
    }
    this.pump();
  }

  private pump(): void {
    while (this.fetching < FETCHES && this.queued.length > 0) {
      const pack = this.queued.shift();
      if (!pack) break;
      this.fetching += 1;
      void this.load(pack).finally(() => {
        this.fetching -= 1;
        this.pump();
      });
    }
  }

  private async load(pack: Pack): Promise<void> {
    try {
      const response = await fetch(new URL(pack.url, this.base));
      if (!response.ok) throw new Error(`${pack.url}: HTTP ${response.status}`);
      const blob = await response.blob();
      this.fetched += blob.size;
      const start = this.manifest.chapters.find((c) => c.id === pack.chapter)?.start ?? 0;
      let offset = 0;
      pack.frames.forEach((local, i) => {
        const size = pack.sizes[i] ?? 0;
        this.bytes[start + local] = blob.slice(offset, offset + size, this.type);
        offset += size;
      });
      this.onChange();
    } catch {
      // Let it be asked for again on the next chapter change.
      this.requested.delete(pack.url);
    }
  }

  /** Whether frame `f`'s bytes are here. */
  has(f: number): boolean {
    return this.bytes[f] !== undefined;
  }

  /** The nearest frame to `f` whose bytes are here, searching within `[lo, hi]`, or -1. */
  nearest(f: number, lo: number, hi: number): number {
    for (let d = 0; d <= hi - lo; d++) {
      if (f - d >= lo && this.has(f - d)) return f - d;
      if (f + d <= hi && this.has(f + d)) return f + d;
    }
    return -1;
  }

  /** The decoded frame `f`, if it is ready. */
  picture(f: number): Picture | undefined {
    const picture = this.decoded.get(f);
    if (picture) {
      // Most recently used last, so eviction takes the oldest.
      this.decoded.delete(f);
      this.decoded.set(f, picture);
    }
    return picture;
  }

  /** Decodes `f` and the next frames in the direction of travel, within `[lo, hi]`. */
  prepare(f: number, direction: number, lo: number, hi: number): void {
    const step = direction < 0 ? -1 : 1;
    for (let i = 0; i <= AHEAD; i++) {
      const g = this.nearest(f + i * step, lo, hi);
      if (g >= 0) this.decodeFrame(g);
      if (this.decoding.size >= DECODES) break;
    }
  }

  private decodeFrame(f: number): void {
    if (this.decoded.has(f) || this.decoding.has(f) || this.decoding.size >= DECODES) return;
    const blob = this.bytes[f];
    if (!blob) return;
    this.decoding.add(f);
    void decode(blob)
      .then((picture) => {
        this.decoded.set(f, picture);
        while (this.decoded.size > KEEP) {
          const oldest = this.decoded.keys().next().value;
          if (oldest === undefined) break;
          const old = this.decoded.get(oldest);
          if (old && "close" in old) old.close();
          this.decoded.delete(oldest);
        }
        this.onChange();
      })
      .catch(() => undefined)
      .finally(() => this.decoding.delete(f));
  }

  /** Frees every decoded frame (crop switch, teardown). */
  dispose(): void {
    for (const picture of this.decoded.values()) if ("close" in picture) picture.close();
    this.decoded.clear();
  }
}
