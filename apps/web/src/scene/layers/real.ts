import * as T from "three";
import { appeared, type Element } from "../store";
import type { Context, Factory, Layer } from "./layer";
import { gpuBytes, gpuCap, handheld, MODELS_CAP } from "../gpuMemory";
import { blockSets } from "../blocks/blocks";
import { blockRows, stoodFor, withFiner, without } from "../blocks/rows";
import type * as Glb from "./glb";
import { afterDraw, meshWith, type Skin } from "./mesh";
import { models as emptyModels } from "./models";
import { pastMesh, type PastMesh } from "./pastMesh";
import { inverted, keyframe, upright } from "./patch";
import {
  choose,
  column,
  laplacian,
  reaches,
  samples,
  sharpWeight,
  split,
  viewOf,
  type Photo,
  type Samples,
} from "./projector";
import type { Look } from "./occupancy";
import { OVERLAP } from "./surfaces";
import { projected, SLOTS, type Slot } from "./projected";
import {
  buildCoverage,
  lodRows,
  plan,
  previewPath,
  release,
  unlit,
  type BuildCoverage,
  type LodRow,
} from "./meshLod";

/**
 * Real: the best photogrammetry the place has. While scanning, the LiDAR mesh
 * textured by projecting the phone's keyframe photos onto it (projected.ts),
 * each surface cell showing the photos that put the most detail on it
 * (projector.ts). After the build, the published textured mesh (`mesh-lod`)
 * replaces that scan's surfaces, coarse level first. Later scans draw over it.
 */

// Thumbnails are small, so many at once. Full frames run beside them, never
// behind them: a scan's stream of new photos used to starve sharpening.
const THUMBS = 6;
const FULLS = 3;
/** Full-resolution photo pixels kept on the GPU: 24 million are about 130 MB with mipmaps. */
const FULL_PIXELS = 24e6;
const MOST_FULL_PIXELS = 72e6;
/** Share of the device's budget full photos may take. */
const FULL_SHARE = 0.25;
/** Selection work per frame, ms; the rest waits for the next frame. */
const WORK_MS = 4;
/** The same while showing the past: a frame of video there costs less than a late one. */
const PAST_WORK_MS = 10;
/** Sharpen only once time has stood still this long. */
const REST_MS = 350;
/** Photos of other instants kept decoded. */
const PAST_PHOTOS = 400;
/** Photos taken this soon after the instant shown are read ahead of playback. */
const PAST_AHEAD_MS = 10_000;
/** A full frame is evicted for a nearer one only past this distance ratio. */
const HYSTERESIS = 1.25;
const RETRY_MS = 3000;
/** Stills nothing shows are kept this long: the surface they saw comes seconds after them. */
const STILLS_KEPT = 60;
/** Photos on their way out that stay on the surface while others come in. */
const LEAVING = 2;
/** A photo takes over from another this gradually while the place is being scanned. */
const FADE_MS = 500;
const LOD_READS = 2;
/** Share of a computer's budget finished models may take; the rest is the live view's. */
const BLOCKS_SHARE = 0.6;

interface Image {
  bitmap: ImageBitmap;
  /** Sensor pixels along u. */
  pixels: number;
  texture?: T.Texture;
}
const photoKey = (e: Element) => e.id + "@" + String(e.version);
interface Entry {
  retired?: boolean;
  /** Not part of the instant shown: kept decoded, chosen by no cell. */
  off?: boolean;
  /** The phone's own small picture of this instant, not saved: the scene head it came over. */
  still?: { head: number; sensor: string };
  element: Element;
  photo?: Photo;
  turn: number;
  thumb?: Image;
  full?: Image;
  depth?: T.DataTexture;
  thumbLoad?: AbortController;
  fullLoad?: AbortController;
  retry: number;
  users: Set<Cell>;
  /** Order of arrival, for each cell's evaluation cursor. */
  index: number;
}
interface Cell {
  /** Kept for another instant: scored against photos, but holding none on the GPU. */
  hidden: boolean;
  material: T.ShaderMaterial;
  back?: "depth" | "stale";
  bind: (sharpen: boolean, immediate: boolean) => void;
  sharpen: boolean;
  /** The photos of the surface it took the place of, until it has chosen its own. */
  before?: ReadonlySet<string>;
  /** Photos on their way out: still on the GPU. */
  leaving: string[];
  /** Moves its fades on. Whether any is still running. */
  fade(now: number): boolean;
  reveal(): void;
  cancel(): void;
  samples: Samples;
  columns: Map<string, Float32Array>;
  /** Entries evaluated, by arrival index. */
  cursor: number;
  chosen: string[];
  displayed: string[];
  dirty: boolean;
  centre: T.Vector3;
  /** Radius around `centre` that holds the whole cell. */
  radius: number;
}

function texture(bitmap: ImageBitmap, anisotropy: number) {
  const map = new T.Texture(bitmap);
  map.flipY = false;
  map.colorSpace = T.SRGBColorSpace;
  map.anisotropy = anisotropy;
  map.needsUpdate = true;
  return map;
}

/** Laplacian variance of a small grey copy, or NaN where no canvas is available. */
function variance(bitmap: ImageBitmap) {
  if (typeof OffscreenCanvas === "undefined") return NaN;
  const scale = Math.min(1, 160 / Math.max(bitmap.width, bitmap.height));
  const w = Math.max(3, Math.round(bitmap.width * scale)),
    h = Math.max(3, Math.round(bitmap.height * scale));
  const ctx = new OffscreenCanvas(w, h).getContext("2d", { willReadFrequently: true });
  if (!ctx) return NaN;
  ctx.drawImage(bitmap, 0, 0, w, h);
  const rgba = ctx.getImageData(0, 0, w, h).data;
  const gray = new Float32Array(w * h);
  for (let i = 0; i < gray.length; i++)
    gray[i] =
      0.299 * (rgba[4 * i] ?? 0) + 0.587 * (rgba[4 * i + 1] ?? 0) + 0.114 * (rgba[4 * i + 2] ?? 0);
  return laplacian(gray, w, h);
}

export const real: Factory = (context) => realWith(context);

/**
 * Real at past instants: everything read stays, and time only decides what is drawn.
 * `replay` takes the room's own packets as of the instant shown.
 */
export function realPast(context: Context) {
  const layer = realWith(context, true);
  return { ...layer, replay: (layer.shape as PastMesh).replay };
}

function realWith(context: Context, past = false) {
  const { state, preview, invalidate, camera, renderer, lod, cutaway, bytes } = context;
  const stats = renderer.domElement.dataset;
  const anisotropy = Math.min(4, renderer.capabilities?.getMaxAnisotropy?.() ?? 1);
  const group = new T.Group();
  const entries = new Map<string, Entry>();
  const latest = new Map<string, Entry>();
  const arrivals: (Entry | undefined)[] = [];
  const cells = new Set<Cell>();
  const variances: number[] = [];
  let closed = false;
  let photoMax: number | undefined;
  let ready = !lod;
  void lod
    ?.then((manifest) => {
      photoMax = manifest?.photoMax ?? undefined;
    })
    .catch(() => undefined)
    .finally(() => {
      ready = true;
      if (!closed) invalidate();
    });

  function map(entry: Entry) {
    const image = entry.full ?? entry.thumb;
    if (!image) return undefined;
    image.texture ??= texture(image.bitmap, anisotropy);
    return image;
  }
  function slotOf(id: string, opacity: number): Slot | undefined {
    const entry = entries.get(id);
    const image = entry && map(entry);
    if (!entry?.photo || !entry.depth || !image?.texture) return undefined;
    return {
      map: image.texture,
      depth: entry.depth,
      view: entry.photo.view,
      k: entry.photo.k,
      pixels: image.pixels,
      sharp: entry.photo.sharp,
      turn: entry.turn,
      opacity,
    };
  }
  function bind(cell: Cell, sharpen = false, immediate = false) {
    cell.bind(sharpen, immediate);
    cell.sharpen = false;
  }
  // A projection holds both its current images and its pending selection
  // until the latter has drawn. Repeated changes release unused candidates.
  function releaseUnused(cell: Cell, ids: string[]) {
    for (const id of ids) {
      if ([cell.chosen, cell.displayed, cell.leaving].some((ids) => ids.includes(id))) continue;
      const entry = entries.get(id);
      if (entry) {
        entry.users.delete(cell);
        idle(entry);
      }
    }
  }
  function displayed(cell: Cell, leaving: string[]) {
    const previous = [...cell.displayed, ...cell.leaving];
    cell.displayed = cell.chosen;
    cell.leaving = leaving;
    releaseUnused(cell, previous);
  }
  /** Free GPU copies of a photo no cell shows; its thumbnail bitmap stays for reuse. */
  function idle(entry: Entry) {
    if (entry.users.size) return;
    entry.thumb?.texture?.dispose();
    if (entry.thumb) entry.thumb.texture = undefined;
    entry.fullLoad?.abort();
    entry.fullLoad = undefined;
    dropFull(entry);
    if (entry.retired) {
      entry.thumb?.bitmap.close();
      entry.depth?.dispose();
      entries.delete(photoKey(entry.element));
    }
  }
  function dropFull(entry: Entry) {
    if (!entry.full) return;
    entry.full.texture?.dispose();
    entry.full.bitmap.close();
    entry.full = undefined;
    for (const cell of entry.users) bind(cell);
  }
  function forget(entry: Entry, replacing = false) {
    if (latest.get(entry.element.id) === entry) latest.delete(entry.element.id);
    entry.retired = true;
    entry.thumbLoad?.abort();
    entry.fullLoad?.abort();
    const key = photoKey(entry.element);
    for (const cell of cells) {
      if (cell.columns.delete(key) && cell.chosen.includes(key)) cell.dirty = true;
    }
    if (entry.index >= 0) arrivals[entry.index] = undefined;
    // A correction or rewind cannot keep evidence that is no longer valid.
    if (!replacing) {
      for (const cell of [...entry.users]) {
        cell.leaving = cell.leaving.filter((id) => id !== key);
        choosePhotos(cell, true);
      }
    }
    if (entries.has(key)) idle(entry);
  }

  async function decode(e: Element, max: number, signal: AbortSignal) {
    const data = await (max ? preview(e.version, signal, max) : preview(e.version, signal));
    signal.throwIfAborted();
    const kf = keyframe(data);
    const bitmap = await createImageBitmap(new Blob([kf.jpeg], { type: "image/jpeg" }));
    if (signal.aborted) {
      bitmap.close();
      signal.throwIfAborted();
    }
    const turned = inverted(bitmap.width, bitmap.height, kf.k[0], kf.k[1]);
    return {
      kf,
      bitmap,
      turn: turned ? upright(e.pose, true) / 90 : 0,
      pixels: turned ? bitmap.height : bitmap.width,
    };
  }
  function loadThumb(entry: Entry) {
    const abort = new AbortController();
    entry.thumbLoad = abort;
    const max = photoMax ?? 0;
    const e = entry.element;
    void decode(e, max, abort.signal)
      .then(async ({ kf, bitmap, turn, pixels }) => {
        let thumb = bitmap;
        if (!max) {
          // No thumbnails on this server: keep a small copy to fall back to.
          const scale = 320 / Math.max(bitmap.width, bitmap.height);
          thumb = await createImageBitmap(bitmap, {
            resizeWidth: Math.max(1, Math.round(bitmap.width * Math.min(1, scale))),
            resizeHeight: Math.max(1, Math.round(bitmap.height * Math.min(1, scale))),
          });
          entry.full = { bitmap, pixels };
        }
        if (abort.signal.aborted) {
          thumb.close();
          if (!max) bitmap.close();
          return;
        }
        const turnedThumb = turn % 2 === 1;
        entry.thumb = { bitmap: thumb, pixels: turnedThumb ? thumb.height : thumb.width };
        const v = variance(thumb);
        if (Number.isFinite(v)) variances.push(v);
        const sorted = variances.toSorted((a, b) => a - b);
        const median = sorted[Math.floor(sorted.length / 2)];
        const depth = new T.DataTexture(kf.depth, kf.w, kf.h, T.RedFormat, T.FloatType);
        depth.needsUpdate = true;
        entry.depth = depth;
        entry.turn = turn;
        entry.photo = {
          id: e.id,
          version: e.version,
          ...viewOf(e.pose),
          k: kf.k,
          // Selection compares like with like: every photo at its first-read size.
          pixels: max ? entry.thumb.pixels : pixels,
          depth: { w: kf.w, h: kf.h, data: kf.depth },
          sharp: Number.isFinite(v) && median && sorted.length >= 4 ? sharpWeight(v, median) : 1,
        };
        // Until this revision decoded, the previous revision remained usable.
        const old = latest.get(e.id);
        if (old && old !== entry && !past) forget(old, true);
        latest.set(e.id, entry);
        entry.index = arrivals.length;
        arrivals.push(entry);
        group.userData.thumbnails = Number(group.userData.thumbnails ?? 0) + (max ? 1 : 0);
        stats.photoLevel ??= max ? "coarse" : "full";
      })
      .catch(() => {
        if (!abort.signal.aborted) entry.retry = Date.now() + RETRY_MS;
      })
      .finally(() => {
        if (entry.thumbLoad === abort) entry.thumbLoad = undefined;
        if (!closed) invalidate();
      });
  }
  let fullPixels = 0;
  // A photo that has to make room goes back to its thumbnail, so give a big GPU more of them.
  const fullLimit = Math.min(
    MOST_FULL_PIXELS,
    Math.max(FULL_PIXELS, ((context.gpu?.cap ?? 0) * FULL_SHARE) / (4 * (4 / 3))),
  );
  function loadFull(entry: Entry) {
    const abort = new AbortController();
    entry.fullLoad = abort;
    void decode(entry.element, 0, abort.signal)
      .then(({ bitmap, pixels }) => {
        if (abort.signal.aborted || entry.full) {
          bitmap.close();
          return;
        }
        entry.full = { bitmap, pixels };
        for (const cell of entry.users) cell.sharpen = true;
      })
      .catch(() => {
        if (!abort.signal.aborted) entry.retry = Date.now() + RETRY_MS;
      })
      .finally(() => {
        if (entry.fullLoad === abort) entry.fullLoad = undefined;
        if (!closed) invalidate();
      });
  }

  // Selection: each cell's photos, from the columns of the photos that see it.
  function choosePhotos(cell: Cell, immediate = false) {
    if (cell.hidden) {
      cell.dirty = true;
      return;
    }
    cell.dirty = false;
    const columns = past
      ? new Map([...cell.columns].filter(([id]) => !entries.get(id)?.off))
      : cell.columns;
    const held = past ? undefined : (cell.before ?? new Set(cell.chosen));
    cell.before = undefined;
    const picked = choose(columns, SLOTS, held);
    const before = cell.chosen;
    cell.chosen = picked;
    for (const id of picked) entries.get(id)?.users.add(cell);
    releaseUnused(cell, before);
    bind(cell, !immediate && cell.displayed.length > 0 && picked.length > 0, immediate);
    // A newly shown photo wants its full frame: decide that on the next frame.
    if (picked.some((id) => !entries.get(id)?.full && !entries.get(id)?.still) && !closed)
      invalidate();
  }
  const eye = () => camera.position;
  function work() {
    const until = performance.now() + (past ? PAST_WORK_MS : WORK_MS);
    const pending = [...cells].filter(
      (c) => c.cursor < arrivals.length || (!c.hidden && (c.dirty || c.sharpen)),
    );
    if (!pending.length) return false;
    if (pending.length > 1)
      pending.sort(
        (a, b) =>
          Number(a.hidden) - Number(b.hidden) ||
          a.centre.distanceToSquared(eye()) - b.centre.distanceToSquared(eye()),
      );
    for (const cell of pending) {
      while (cell.cursor < arrivals.length) {
        const entry = arrivals[cell.cursor++];
        if (!entry?.photo || !reaches(entry.photo, cell.centre, cell.radius)) continue;
        const values = column(entry.photo, cell.samples);
        if (values) {
          cell.columns.set(photoKey(entry.element), values);
          cell.dirty = true;
        }
        if (cell.cursor < arrivals.length && performance.now() > until) return true;
      }
      if (cell.dirty) choosePhotos(cell);
      else if (cell.sharpen) bind(cell, true);
      cell.reveal();
      if (performance.now() > until) return true;
    }
    return false;
  }

  // Promote only on the frame after the renderer has submitted the new projection.
  const promotions = new Set<() => void>();
  const fading = new Set<Cell>();
  const skin: Skin = {
    surface(geometry, color, pose, before) {
      const shownBefore = before?.photos?.();
      const node = new T.Group();
      if (pose) {
        node.position.fromArray(pose);
        node.quaternion.fromArray(pose, 3).normalize();
      }
      node.updateMatrix();
      const parts = split(geometry);
      const owned: { cell: Cell; material: T.ShaderMaterial; geometry: T.BufferGeometry }[] = [];
      for (const part of parts) {
        const skinned = projected(cutaway, color || 0xd5dbe2);
        const { material } = skinned;
        const surface = new T.Mesh(part, material);
        surface.userData.pick = true;
        node.add(surface);
        const s = samples(part, node.matrix);
        part.computeBoundingSphere();
        // An already textured replacement must not flash grey while selection
        // for this cell is waiting for the next frame's work budget.
        surface.visible = past || !arrivals.length;
        let staged: T.Mesh<T.BufferGeometry, T.ShaderMaterial> | undefined;
        let promote: (() => void) | undefined;
        // How far in each photo on the surface is, 0 to 1, and which way it goes.
        let mix = new Map<string, { from: number; to: number; since: number }>();
        let order: string[] = [];
        let solid = false;
        // Below zero: this weight, but never see-through.
        const opacity = (id: string, now: number) => {
          const much = Math.max(level(id, now), 1e-3);
          return solid && mix.get(id)?.to ? -much : much;
        };
        const level = (id: string, now: number) => {
          const m = mix.get(id);
          if (!m) return 0;
          return m.from + (m.to - m.from) * Math.min(1, (now - m.since) / FADE_MS);
        };
        /** Put the chosen photos on, over the ones they replace. */
        function apply(immediate: boolean) {
          const now = performance.now();
          const ids = cell.chosen;
          // Nothing to fade from on a surface that has not been seen yet.
          const cut = immediate || past || !surface.visible;
          const leaving = cut
            ? []
            : [...new Set([...cell.displayed, ...cell.leaving])].filter(
                (id) => !ids.includes(id) && level(id, now) > 0,
              );
          const kept = leaving.slice(0, Math.max(LEAVING, SLOTS - ids.length));
          // Where only a photo that had no room was, its successor stands at once: never bare.
          solid = leaving.length > kept.length;
          const next: typeof mix = new Map();
          // The least useful of the new photos wait until the old ones are out.
          for (const id of ids.slice(0, SLOTS - kept.length))
            next.set(id, { from: cut ? 1 : level(id, now), to: 1, since: now });
          for (const id of kept) next.set(id, { from: level(id, now), to: 0, since: now });
          mix = next;
          const slots: Slot[] = [];
          order = [];
          for (const id of mix.keys()) {
            const slot = slotOf(id, opacity(id, now));
            if (!slot) continue;
            slots.push(slot);
            order.push(id);
          }
          skinned.bind(slots);
          displayed(
            cell,
            [...mix].filter(([, m]) => !m.to).map(([id]) => id),
          );
          if ([...mix.values()].some((m) => m.from !== m.to)) {
            fading.add(cell);
            invalidate();
          } else fading.delete(cell);
        }
        const cell: Cell = {
          before: shownBefore?.length ? new Set(shownBefore) : undefined,
          leaving: [],
          fade(now) {
            order.forEach((id, i) => skinned.uniforms.photoInfo.value[i]?.setW(opacity(id, now)));
            if ([...mix.values()].some((m) => m.from !== m.to && now - m.since < FADE_MS))
              return true;
            for (const m of mix.values()) m.from = m.to;
            solid = false;
            const out = cell.leaving;
            if (out.length) {
              cell.leaving = [];
              for (const id of out) mix.delete(id);
              const kept = order.filter((id) => !out.includes(id));
              skinned.bind(kept.flatMap((id) => slotOf(id, 1) ?? []));
              order = kept;
              releaseUnused(cell, out);
              if (cell.chosen.some((id) => !mix.has(id))) {
                apply(false);
                return fading.has(cell);
              }
            }
            return false;
          },
          hidden: false,
          material,
          sharpen: false,
          reveal() {
            surface.visible = true;
          },
          cancel() {
            if (promote) promotions.delete(promote);
            promote = undefined;
            staged?.removeFromParent();
            staged?.material.dispose();
            staged = undefined;
          },
          bind(sharpen, immediate) {
            cell.cancel();
            if (!sharpen) {
              apply(immediate);
              return;
            }
            // Warm the exact projected pass without touching colour or depth.
            // The thumbnail is still bound if the cell is culled or superseded.
            const candidate = projected(cutaway, color || 0xd5dbe2);
            candidate.bind(cell.chosen.flatMap((id) => slotOf(id, 1) ?? []));
            candidate.material.depthWrite = false;
            candidate.material.colorWrite = false;
            staged = new T.Mesh(part, candidate.material);
            promote = () => {
              apply(false);
              if (cell.chosen.some((id) => entries.get(id)?.full)) stats.photoLevel = "full";
              cell.cancel();
            };
            staged.onAfterRender = () => {
              if (promote) {
                promotions.add(promote);
                invalidate();
              }
            };
            node.add(staged);
          },
          samples: s,
          columns: new Map(),
          cursor: 0,
          chosen: [],
          displayed: [],
          dirty: false,
          centre: (part.boundingSphere?.center.clone() ?? new T.Vector3()).applyMatrix4(
            node.matrix,
          ),
          radius: part.boundingSphere?.radius ?? 0,
        };
        surface.onAfterRender = () => {
          if (!stats.photoAt && cell.chosen.length) stats.photoAt = String(Date.now());
        };
        cells.add(cell);
        owned.push({ cell, material, geometry: part });
      }
      if (!closed) invalidate();
      return {
        node,
        back(reason) {
          for (const { cell } of owned) cell.back = reason;
        },
        show(on) {
          for (const { cell } of owned) {
            if (cell.hidden === !on) continue;
            cell.hidden = !on;
            if (on) choosePhotos(cell, true);
            else {
              cell.cancel();
              const before = new Set([...cell.chosen, ...cell.displayed, ...cell.leaving]);
              cell.chosen = cell.displayed = cell.leaving = [];
              fading.delete(cell);
              releaseUnused(cell, [...before]);
            }
          }
        },
        photos: () => [...new Set(owned.flatMap(({ cell }) => cell.displayed))],
        ready: () => owned.every(({ cell }) => cell.cursor >= arrivals.length),
        dispose() {
          node.removeFromParent();
          for (const { cell, material, geometry: part } of owned) {
            cell.cancel();
            cells.delete(cell);
            fading.delete(cell);
            for (const id of new Set([...cell.chosen, ...cell.displayed, ...cell.leaving])) {
              const entry = entries.get(id);
              entry?.users.delete(cell);
              if (entry) idle(entry);
            }
            material.dispose();
            part.dispose();
          }
          if (!parts.includes(geometry)) geometry.dispose();
        },
      };
    },
  };
  const shape = past ? pastMesh(context, skin) : meshWith(context, skin);
  group.add(shape.group);
  group.userData.mesh = shape.group;

  // After the build: the published textured mesh.
  const built = new T.Group();
  built.name = "mesh-lod";
  group.add(built);
  const shared = context.models ?? emptyModels();
  const { tiles, drawn, reads, failed: failedTiles } = shared;
  /** Bytes the models read whole take. */
  const whole = () => {
    let sum = 0;
    for (const { node } of tiles.values())
      sum += small ? Number(node.userData.bytes ?? 0) : gpuBytes(node);
    return sum;
  };
  /** What the live head draws: kept through a visit to the past. */
  const headKeys = () => new Set(lodRows(state.store.getState().elements).map((r) => r.key));
  let loader: Promise<typeof Glb> | undefined;
  const gltf = () => (loader ??= import("./glb"));
  const small = handheld();
  async function glb(url: string, signal: AbortSignal) {
    if (/^(https?:)?\/\//.test(url)) {
      const response = await fetch(url, { signal });
      if (!response.ok) throw Error("Mesh unavailable");
      return response.arrayBuffer();
    }
    if (!bytes) throw Error("Mesh unavailable");
    return bytes(previewPath(url), signal);
  }
  function readTile(row: LodRow) {
    const abort = new AbortController();
    reads.set(row.key, abort);
    void Promise.all([glb(row.url, abort.signal), gltf()])
      .then(async ([data, { readGlb, contents, kept, pageSide }]) => {
        let side = Infinity;
        let bytes = 0;
        if (small) {
          // A phone's browser closes a page that takes too much memory, so what every model
          // keeps has to fit. The coarse level always loads; a finer one that doesn't fit, not.
          const model = contents(data);
          const room = MODELS_CAP - whole() - (shared.blocks?.bytes ?? 0);
          const fits = pageSide(model, data.byteLength, room);
          if (fits === null && row.lod > 0) {
            if (!abort.signal.aborted) failedTiles.set(row.key, Infinity);
            return;
          }
          side = fits ?? 2048;
          bytes = kept(model, side);
        }
        const node = await readGlb(data, side);
        node.userData.bytes = bytes;
        // The live view may still want a model that a closed visit to the past was reading.
        if (abort.signal.aborted || (closed && !past)) {
          release(node);
          return;
        }
        unlit(node, row.lod, cutaway);
        node.name = "lod:" + String(row.lod);
        // The model is in its own scan's frame; the element says where that scan
        // sits in the place (a revisit, or a scan moved after it was aligned).
        const pose = row.element.pose as readonly number[] | undefined;
        if (pose?.length === 7) {
          node.position.fromArray(pose);
          node.quaternion.fromArray(pose, 3).normalize();
        }
        built.add(node);
        tiles.set(row.key, { row, node });
        afterDraw(node, () => {
          drawn.add(row.key);
          invalidate();
        });
      })
      .catch(() => {
        if (abort.signal.aborted) return;
        failedTiles.set(row.key, Date.now() + RETRY_MS);
        // Retry on a frame of its own: a finished scan may never draw another.
        setTimeout(() => {
          if (!closed) invalidate();
        }, RETRY_MS + 10);
      })
      .finally(() => {
        reads.delete(row.key);
        invalidate();
      });
  }
  /** Only retire live revisions once the whole coarse level can stand in for them. */
  function builds(elements: readonly Element[]) {
    const levels = lodRows(elements);
    const cut = context.range
      ? blockRows(elements, levels).filter((row) => shared.blocks?.usable(row) ?? true)
      : [];
    const rows = without(levels, cut);
    const keys = new Set(rows.map((r) => r.key));
    const foreign = [...tiles.keys(), ...reads.keys()].some((key) => !keys.has(key));
    const spare = past && foreign ? headKeys() : undefined;
    for (const [key, { node }] of tiles) {
      if (keys.has(key)) {
        if (node.parent !== built) built.add(node);
      } else if (spare?.has(key)) node.removeFromParent();
      else {
        release(node);
        tiles.delete(key);
        drawn.delete(key);
        // Its memory is free: a model that didn't fit may now.
        for (const [other, until] of failedTiles) if (until === Infinity) failedTiles.delete(other);
      }
    }
    for (const [key, abort] of reads) if (!keys.has(key) && !spare?.has(key)) abort.abort();
    if (!rows.length) {
      shared.blocks?.frame([], built, 0);
      delete stats.realLod;
      return undefined;
    }
    const { visible, visibleKeys, next, liveHidden, covered } = plan(
      rows,
      new Set(tiles.keys()),
      camera.position,
      drawn,
    );
    for (const { row, node } of tiles.values()) node.visible = visibleKeys.has(row.key);
    for (const row of next) {
      if (reads.size >= LOD_READS) break;
      // One full model at a time on a phone: each is decoded at its full size first.
      if (small && row.lod > 0 && reads.size) break;
      if (reads.has(row.key) || (failedTiles.get(row.key) ?? 0) > Date.now()) continue;
      readTile(row);
    }
    stats.realLod = [...visible].join(" ");
    const { range } = context;
    if (cut.length && range)
      shared.blocks ??= blockSets({
        ...context,
        read: (url, signal, start, length) => range(previewPath(url), signal, start, length),
      });
    if (shared.blocks) {
      const most = small ? MODELS_CAP : (context.gpu?.cap ?? gpuCap()) * BLOCKS_SHARE;
      const head = past ? state.store.getState().elements : [];
      const kept = new Set(blockRows(head, lodRows(head)).map((row) => row.key));
      const opening = rows.some((row) => row.lod === 0 && reads.has(row.key));
      const standing = shared.blocks.frame(cut, built, most - whole(), kept, opening);
      const behind = stoodFor(rows, standing);
      for (const key of behind) {
        const tile = tiles.get(key);
        if (tile) tile.node.visible = false;
      }
    }
    if (liveHidden) return levels;
    return covered.length ? withFiner(covered, levels) : undefined;
  }

  /** The phone's own picture of this instant, on the surface a second before any saved photo. */
  function addStill(look: Look, picture: ImageBitmap) {
    const id = "still:" + look.sensor + ":" + String(look.ms);
    const element = {
      id,
      version: look.ms,
      layer: "photo",
      class: "still",
      pose: look.pose,
    } as unknown as Element;
    const { w, h, data } = look.depth;
    const depth = new T.DataTexture(data, w, h, T.RedFormat, T.FloatType);
    depth.needsUpdate = true;
    // Counted coarser than it is: the saved photo of the same view must always win.
    const pixels = picture.width / 3;
    const blur = variance(picture);
    const sorted = variances.toSorted((a, b) => a - b);
    const median = sorted[Math.floor(sorted.length / 2)];
    const entry: Entry = {
      ...fresh(element),
      still: { head: state.store.getState().version, sensor: look.sensor },
      thumb: { bitmap: picture, pixels },
      depth,
      index: arrivals.length,
      photo: {
        id,
        version: look.ms,
        ...viewOf(look.pose),
        k: look.k,
        pixels,
        depth: look.depth,
        sharp:
          Number.isFinite(blur) && median && sorted.length >= 4 ? sharpWeight(blur, median) : 1,
      },
    };
    entries.set(photoKey(element), entry);
    arrivals.push(entry);
    invalidate();
  }
  /** Stills no surface shows, or whose scan has gone or is in the build by now. */
  function tidyStills() {
    const { scans } = state.store.getState();
    let behind: number | undefined;
    for (const entry of [...entries.values()]) {
      if (!entry.still || entry.retired) continue;
      const { sensor, head } = entry.still;
      behind ??= Math.min(arrivals.length, ...[...cells].map((c) => c.cursor));
      if (
        !scans.some((s) => s.sensorId === sensor) ||
        (build && head < build.builtThrough("mesh:" + sensor)) ||
        (!entry.users.size && entry.index < behind && entry.index < arrivals.length - STILLS_KEPT)
      )
        forget(entry);
    }
  }

  // A live packet can precede its stored chunk. Record the head it arrived over.
  const scanning = new Map<string, number>();
  let retry: ReturnType<typeof setTimeout> | undefined;
  let rows: readonly Element[] | undefined;
  let coveredCount = 0;
  let build: BuildCoverage | undefined;
  let shownAt: number | undefined;
  let movedAt = 0;
  let rest: ReturnType<typeof setTimeout> | undefined;
  /** Whether time has stood still long enough to spend on full-resolution photos. */
  function resting(ms: number) {
    if (!past) return true;
    const now = performance.now();
    if (ms !== shownAt) {
      shownAt = ms;
      movedAt = now;
      clearTimeout(rest);
      rest = setTimeout(invalidate, REST_MS + 10);
    }
    return now - movedAt >= REST_MS;
  }
  /** Turn photos on and off for the instant shown. Nothing decoded is thrown away. */
  function switchPhotos(photos: ReadonlyMap<string, Element>, ms: number) {
    const lit = new Set<string>();
    for (const entry of entries.values()) {
      const on = photos.get(entry.element.id)?.version === entry.element.version;
      if (on === !entry.off) continue;
      entry.off = !on;
      if (on) lit.add(photoKey(entry.element));
      // A later photo must not colour an earlier instant, not even for a frame.
      else for (const cell of [...entry.users]) choosePhotos(cell, true);
    }
    if (lit.size)
      for (const cell of cells) for (const id of lit) if (cell.columns.has(id)) cell.dirty = true;
    const soon = new Set<string>();
    for (const e of state.store.getState().review?.elements ?? []) {
      if (e.layer !== "photo" || e.class !== "keyframe") continue;
      const at = appeared(e);
      if (at <= ms || at > ms + PAST_AHEAD_MS) continue;
      const key = photoKey(e);
      soon.add(key);
      if (!entries.has(key)) entries.set(key, { ...fresh(e), off: true });
    }
    const spare = [...entries].filter(([key, entry]) => entry.off && !soon.has(key));
    for (const [, entry] of spare.slice(0, Math.max(0, spare.length - PAST_PHOTOS))) forget(entry);
  }
  const fresh = (element: Element): Entry => ({
    element,
    turn: 0,
    retry: 0,
    users: new Set(),
    index: -1,
  });
  return {
    group,
    shape,
    frame(ms) {
      if (!group.visible) return;
      const elements = state.at(ms).elements;
      let swaps = 0;
      for (const promote of promotions) {
        promote();
        if (++swaps === 32) break;
      }
      if (promotions.size) invalidate();
      const levels = builds(elements);
      if (elements !== rows || (levels?.length ?? 0) !== coveredCount) {
        rows = elements;
        coveredCount = levels?.length ?? 0;
        build = levels && buildCoverage(levels, elements);
        const photos = new Map(
          (build?.live ?? elements)
            .filter((e) => e.layer === "photo" && e.class === "keyframe")
            .map((e) => [e.id, e]),
        );
        for (const entry of past ? [] : [...entries.values()]) {
          if (entry.still) continue;
          const e = photos.get(entry.element.id);
          if (e?.version === entry.element.version && !entry.retired) continue;
          if (ms === Infinity && e && e.version > entry.element.version && entry.users.size)
            continue;
          forget(entry);
        }
        for (const e of photos.values())
          if (!entries.has(photoKey(e))) entries.set(photoKey(e), fresh(e));
        if (past) switchPhotos(photos, ms);
      }
      if (ms === Infinity && scanning.size) {
        for (const scan of state.store.getState().scans)
          if (scan.stoppedAt && scan.sensorId && scanning.delete(scan.sensorId))
            shape.leave(scan.sensorId, true);
        if (build) {
          for (const [id, head] of scanning)
            if (head < build.builtThrough("mesh:" + id)) scanning.delete(id);
        }
      }
      shape.group.visible = true;
      const live = shape.frame(ms, build);
      shape.group.visible = !build || live || (ms === Infinity && scanning.size > 0);
      stats.realLive = String(shape.group.visible);
      if (ready) {
        const now = Date.now();
        const distance = (entry: Entry) =>
          new T.Vector3().fromArray(entry.element.pose).distanceToSquared(eye());
        let busy = 0;
        const missing: Entry[] = [];
        const wanted: Entry[] = [];
        let fulls = 0;
        for (const entry of entries.values()) {
          if (entry.retired) continue;
          if (entry.thumbLoad) busy++;
          if (entry.fullLoad) fulls++;
          if (!entry.photo && !entry.thumbLoad && entry.retry <= now) missing.push(entry);
          else if (entry.still) continue;
          else if (entry.users.size && !entry.full && !entry.fullLoad && entry.retry <= now)
            wanted.push(entry);
        }
        missing.sort((a, b) => Number(!!a.off) - Number(!!b.off) || distance(a) - distance(b));
        for (const entry of missing) {
          if (busy >= THUMBS) break;
          busy++;
          loadThumb(entry);
        }
        // Sharpen the photos on screen nearest the camera, within the GPU budget.
        wanted.sort((a, b) => distance(a) - distance(b));
        fullPixels = 0;
        const held: Entry[] = [];
        for (const entry of entries.values())
          if (entry.full) {
            fullPixels += entry.full.bitmap.width * entry.full.bitmap.height;
            held.push(entry);
          }
        held.sort((a, b) => distance(b) - distance(a));
        const sharpen = resting(ms);
        const limit = past ? FULL_PIXELS / 2 : fullLimit;
        for (const entry of wanted) {
          if (!sharpen || fulls >= FULLS) break;
          const area = (entry.thumb?.bitmap.width ?? 0) * (entry.thumb?.bitmap.height ?? 0);
          // A full frame is about (full / thumb)² larger; assume 4× when unknown.
          const estimate = Math.max(area * 4, 1);
          for (let far = held[0]; far?.full && fullPixels + estimate > limit; far = held[0]) {
            if (distance(far) < distance(entry) * HYSTERESIS * HYSTERESIS) break;
            held.shift();
            fullPixels -= far.full.bitmap.width * far.full.bitmap.height;
            dropFull(far);
          }
          if (fullPixels + estimate > limit) break;
          fulls++;
          fullPixels += estimate;
          loadFull(entry);
        }
        const retryAt = [...entries.values()].reduce(
          (soonest, e) => (e.retry > now ? Math.min(soonest, e.retry) : soonest),
          Infinity,
        );
        if (retryAt < Infinity && !retry)
          retry = setTimeout(() => {
            retry = undefined;
            invalidate();
          }, retryAt - now);
      }
      tidyStills();
      if (work()) invalidate();
      const time = performance.now();
      for (const cell of fading) if (!cell.fade(time)) fading.delete(cell);
      if (fading.size) invalidate();
      let textured = 0;
      let onScreen = 0;
      for (const cell of cells) {
        if (cell.hidden) continue;
        onScreen++;
        // Keep stale bundles behind builds and live depth behind live triangles.
        let offset = cell.back ? 4 : 1;
        if (build && cell.back !== "stale")
          offset = cell.back === "depth" ? build.offset : build.offset - 1;
        cell.material.polygonOffsetFactor = cell.material.polygonOffsetUnits = offset;
        if (cell.chosen.length) textured++;
      }
      stats.realPhotos = String(arrivals.filter(Boolean).length);
      stats.realFull = String([...entries.values()].filter((e) => e.full).length);
      stats.realCells = String(onScreen);
      stats.realTextured = String(textured);
    },
    previewMesh(id, p) {
      scanning.set(id, state.store.getState().version);
      shape.previewMesh?.(id, p);
    },
    packet(id, p, color) {
      if (p.kind === "add" || p.kind === "update") scanning.set(id, state.store.getState().version);
      shape.packet?.(id, p, color);
    },
    look(look, picture) {
      shape.look?.(look, picture);
      if (past || closed) picture.close();
      else addStill(look, picture);
    },
    shows(triangle, sensor, head) {
      if (build && head < build.builtThrough("mesh:" + sensor)) return true;
      return shape.drawn?.covers(...triangle, OVERLAP) ?? false;
    },
    shown: () => (shape.drawn?.revision ?? 0) + coveredCount,
    leave(id) {
      scanning.delete(id);
      shape.leave(id);
    },
    dispose() {
      closed = true;
      clearTimeout(retry);
      clearTimeout(rest);
      void shape.dispose?.();
      if (past) for (const node of [...built.children]) node.removeFromParent();
      else {
        for (const abort of reads.values()) abort.abort();
        for (const { node } of tiles.values()) release(node);
        tiles.clear();
        shared.blocks?.dispose();
        shared.blocks = undefined;
      }
      for (const entry of [...entries.values()]) forget(entry);
    },
  } satisfies Layer & { shape: unknown };
}
