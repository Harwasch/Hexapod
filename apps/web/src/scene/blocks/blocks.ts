import * as T from "three";
import type * as Glb from "../layers/glb";
import type { Cutaway } from "../cutaway";
import { handheld, setTextureBytes } from "../gpuMemory";
import { release, unlit } from "../layers/meshLod";
import { choose, type Model, type View } from "./choose";
import { FIRST, indexEnd, pictureBytes, readIndex, type Block } from "./pack";
import type { BlockRow } from "./rows";

/**
 * Smart loading: draws finished models from their block files, sharpest where they fill the
 * screen, within one memory limit for the whole place. `choose.ts` decides; this reads, uploads
 * and drops. A block is drawn only once its pictures are on the GPU, and its parent until then.
 */

/** Requests at once, at rest and while the camera moves. Each brings a block's four parts. */
const READS = 4;
const READS_MOVING = 1;
/** The camera counts as moving until it has stood still this long. */
const REST_MS = 200;
const RETRY_MS = 3000;
/** Times a file's index may fail before its model goes back to its plain levels. */
const TRIES = 3;
/** Put on the GPU in one frame while the picture stands still: this many bytes, and nothing more
 * once this much time went. While the camera moves it is one block: more would be a hitch. */
const UPLOAD_BYTES = 8 * 2 ** 20;
const UPLOAD_MS = 20;
/** Error that may show, drawn pixels: a phone's are too small to tell one apart. */
const TARGET = 1;
const TARGET_SMALL = 2;

interface Held {
  node?: T.Object3D;
  /** Read and decoded, its pictures not yet on the GPU. */
  ready?: T.Object3D;
  read?: AbortController;
  /** The request it comes with, shared with its neighbours. */
  request?: Promise<ArrayBuffer>;
  retry?: number;
  used: number;
}
interface Set_ {
  row: BlockRow;
  group: T.Group;
  blocks?: Block[];
  index?: AbortController;
  held: Map<number, Held>;
  failures: number;
  retry: number;
}
export type ReadRange = (
  url: string,
  signal: AbortSignal,
  start: number,
  length: number,
) => Promise<ArrayBuffer>;

interface Options {
  renderer: T.WebGLRenderer;
  camera: T.PerspectiveCamera;
  read: ReadRange;
  invalidate: () => void;
  cutaway?: Cutaway;
}

/** The pictures of a block, each once. */
function maps(node: T.Object3D) {
  const found = new Set<T.Texture>();
  node.traverse((n) => {
    if (!(n instanceof T.Mesh)) return;
    const { map } = n.material as T.MeshBasicMaterial;
    if (map) found.add(map);
  });
  return [...found];
}

export function blockSets({ renderer, camera, read, invalidate, cutaway }: Options) {
  const sets = new Map<string, Set_>();
  /** Files given up on: remembered after the model itself is gone. */
  const broken = new Set<string>();
  const small = handheld();
  const target = small ? TARGET_SMALL : TARGET;
  const canvas = renderer.domElement;
  const stats = canvas.dataset;
  let loader: Promise<typeof Glb> | undefined;
  let compressed = true;
  let disposed = false;
  let lost = false;
  let tick = 0;
  let movedAt = -Infinity;
  let restTimer: ReturnType<typeof setTimeout> | undefined;
  const last = new T.Matrix4();
  const frustum = new T.Frustum();
  const matrix = new T.Matrix4();
  const inverse = new T.Matrix4();
  const eye = new T.Vector3();

  const geometry = (b: Block) =>
    // The page keeps a copy too: turning about a clicked point asks where it lies.
    b.geometry * 2;
  const cost = (b: Block) =>
    geometry(b) + b.pictures.reduce((sum, p) => sum + pictureBytes(p, compressed), 0);

  function drop(set: Set_, id: number) {
    const held = set.held.get(id);
    held?.read?.abort();
    for (const node of [held?.node, held?.ready]) if (node) discard(node);
    set.held.delete(id);
  }
  function discard(node: T.Object3D) {
    for (const map of maps(node)) close(map);
    release(node);
  }
  function close(map: T.Texture) {
    const image = map.image as { close?: () => void } | undefined;
    image?.close?.();
  }
  function empty(set: Set_) {
    set.index?.abort();
    set.index = undefined;
    for (const id of [...set.held.keys()]) drop(set, id);
  }
  function remove(key: string) {
    const set = sets.get(key);
    if (!set) return;
    empty(set);
    set.group.removeFromParent();
    sets.delete(key);
  }
  function retrySoon() {
    // A finished place may never draw another frame by itself.
    setTimeout(() => {
      if (!disposed) invalidate();
    }, RETRY_MS + 10);
  }

  function readBlocks(set: Set_) {
    const abort = (set.index = new AbortController());
    void (async () => {
      let data = await read(set.row.url, abort.signal, 0, FIRST);
      const end = indexEnd(data);
      if (end > data.byteLength) {
        const rest = await read(set.row.url, abort.signal, data.byteLength, end - data.byteLength);
        data = await new Blob([data, rest]).arrayBuffer();
      }
      set.blocks = readIndex(data);
      set.failures = 0;
    })()
      .catch(() => {
        if (abort.signal.aborted) return;
        if (++set.failures >= TRIES) broken.add(set.row.key);
        set.retry = Date.now() + RETRY_MS;
        retrySoon();
      })
      .finally(() => {
        if (set.index === abort) set.index = undefined;
        if (!disposed) invalidate();
      });
  }
  /** Blocks that lie side by side in the file, in one request. */
  function readSome(set: Set_, blocks: Block[]) {
    const from = blocks[0];
    const to = blocks.at(-1);
    if (!from || !to) return;
    const request = new AbortController();
    const waiting = new Map(blocks.map((b) => [b.id, new AbortController()]));
    const data = read(set.row.url, request.signal, from.start, to.start + to.length - from.start);
    for (const block of blocks) {
      const abort = waiting.get(block.id) ?? new AbortController();
      const held: Held = { read: abort, request: data, used: tick };
      set.held.set(block.id, held);
      // The request ends early only when nobody waits for any part of it.
      abort.signal.addEventListener("abort", () => {
        waiting.delete(block.id);
        if (!waiting.size) request.abort();
      });
      void (async () => {
        const [all, { readBlockGlb }] = await Promise.all([
          data,
          (loader ??= import("../layers/glb")),
        ]);
        if (abort.signal.aborted) return;
        const at = block.start - from.start;
        const node = await readBlockGlb(all.slice(at, at + block.length), renderer);
        // Aborted or not is asked again: decoding took a while.
        if (set.held.get(block.id) !== held) {
          discard(node);
          return;
        }
        unlit(node, 1, cutaway);
        held.ready = node;
      })()
        .catch(() => {
          if (abort.signal.aborted) return;
          // Its parent stays on screen, however long this takes.
          held.retry = Date.now() + RETRY_MS;
          retrySoon();
        })
        .finally(() => {
          waiting.delete(block.id);
          held.read = held.request = undefined;
          if (!disposed) invalidate();
        });
    }
  }
  /** Put a block's pictures on the GPU, so that showing it costs no more than its shape. */
  function upload(held: Held) {
    const node = held.ready;
    if (!node) return;
    for (const map of maps(node)) {
      const image = map.image as { width: number; height: number };
      const { width, height } = image;
      const packed = map instanceof T.CompressedTexture;
      const bytes = packed
        ? (map.mipmaps as { data: ArrayBufferView }[]).reduce((n, m) => n + m.data.byteLength, 0)
        : width * height * 4 * (4 / 3);
      renderer.initTexture(map);
      setTextureBytes(map, bytes);
      // The GPU has them: the decoded copies would double what a phone holds.
      close(map);
      if (packed) map.mipmaps = [];
      else map.image = { width, height };
    }
    held.ready = undefined;
    held.node = node;
  }

  function viewOf(group: T.Group, pixels: number): View {
    group.updateWorldMatrix(true, false);
    inverse.copy(group.matrixWorld).invert();
    eye.setFromMatrixPosition(camera.matrixWorld).applyMatrix4(inverse);
    matrix
      .multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse)
      .multiply(group.matrixWorld);
    frustum.setFromProjectionMatrix(matrix);
    return {
      eye: eye.toArray(),
      // Not the far plane: the place ends before it.
      planes: frustum.planes
        .slice(0, 4)
        .map(({ normal: n, constant }) => [n.x, n.y, n.z, constant] as const),
      pixels,
    };
  }

  // Everything uploaded is gone with a lost context, and its decoded copy went long before.
  const forget = () => {
    lost = true;
    for (const set of sets.values()) empty(set);
  };
  const restored = () => {
    lost = false;
  };
  canvas.addEventListener("webglcontextlost", forget);
  canvas.addEventListener("webglcontextrestored", restored);

  return {
    /** Whether this model is drawn from blocks, or would be: false once its file failed. */
    usable: (row: BlockRow) => !broken.has(row.key),
    /** Bytes held or on their way. */
    get bytes() {
      let sum = 0;
      for (const set of sets.values())
        for (const id of set.held.keys()) {
          const block = set.blocks?.[id];
          if (block) sum += cost(block);
        }
      return sum;
    },
    /**
     * Draw `rows` into `home` with at most `room` bytes. Models not in `rows` leave the screen,
     * and give up their memory first; those not in `kept` either go at once. Returns the models
     * whose coarse whole is on screen. While `opening`, only indexes are read: the line belongs to
     * the coarse levels that open the place.
     */
    frame(
      rows: readonly BlockRow[],
      home: T.Group,
      room: number,
      kept: ReadonlySet<string> = new Set(),
      opening = false,
    ): BlockRow[] {
      if (disposed || lost) return [];
      tick++;
      const now = performance.now();
      const shown = new Set(rows.map((r) => r.key));
      for (const [key, set] of sets) {
        if (shown.has(key)) continue;
        if (kept.has(key)) set.group.removeFromParent();
        else remove(key);
      }
      if (!rows.length) {
        delete stats.blocks;
        delete stats.blocksMb;
        delete stats.blocksHeld;
        delete stats.blocksError;
        delete stats.blocksBusy;
        return [];
      }
      compressed = ["bptc", "astc", "etc", "s3tc"].some((name) =>
        renderer.extensions.has(
          {
            bptc: "EXT_texture_compression_bptc",
            astc: "WEBGL_compressed_texture_astc",
            etc: "WEBGL_compressed_texture_etc",
            s3tc: "WEBGL_compressed_texture_s3tc",
          }[name] ?? "",
        ),
      );
      camera.updateMatrixWorld();
      if (!last.equals(camera.matrixWorld)) {
        last.copy(camera.matrixWorld);
        movedAt = now;
        clearTimeout(restTimer);
        restTimer = setTimeout(invalidate, REST_MS + 10);
      }
      const moving = now - movedAt < REST_MS;

      const live: { set: Set_; blocks: Block[] }[] = [];
      for (const row of rows) {
        let set = sets.get(row.key);
        if (!set) {
          const group = new T.Group();
          group.name = "blocks";
          set = { row, group, held: new Map(), failures: 0, retry: 0 };
          sets.set(row.key, set);
        }
        set.row = row;
        const pose = row.element.pose as readonly number[];
        if (pose.length === 7) {
          set.group.position.fromArray(pose);
          set.group.quaternion.fromArray(pose, 3).normalize();
        }
        if (set.group.parent !== home) home.add(set.group);
        if (set.blocks) live.push({ set, blocks: set.blocks });
        else if (!set.index && set.retry <= Date.now()) readBlocks(set);
      }

      const models = () => {
        const height = canvas.clientHeight * Math.min(window.devicePixelRatio || 1, 2);
        const pixels = height / (2 * Math.tan((camera.getEffectiveFOV() * Math.PI) / 360));
        return live.map(({ set, blocks }): Model => ({
          blocks,
          view: viewOf(set.group, pixels),
          cost,
          loaded: (id) => !!set.held.get(id)?.node,
        }));
      };
      const ready: { held: Held; bytes: number }[] = [];
      const views = models();
      const choice = choose(views, room, target);
      for (const { model, id } of choice.want) {
        const entry = live[model];
        const held = entry?.set.held.get(id);
        const block = entry?.blocks[id];
        if (!held || !block) continue;
        held.used = tick;
        if (held.ready) ready.push({ held, bytes: cost(block) });
      }
      let uploaded = 0;
      let sent = 0;
      for (const { held, bytes } of ready) {
        sent += bytes;
        // The first always goes, however large.
        if (uploaded && (moving || sent > UPLOAD_BYTES || performance.now() - now > UPLOAD_MS))
          break;
        upload(held);
        uploaded++;
      }
      const { want, draw, held: coarser, worst } = uploaded ? choose(views, room, target) : choice;
      if (ready.length > uploaded) invalidate();

      // Draw.
      const visible = live.map(() => new Set<number>());
      for (const { model, id } of draw) visible[model]?.add(id);
      live.forEach(({ set }, i) => {
        for (const [id, { node }] of set.held) {
          if (!node) continue;
          if (!visible[i]?.has(id)) node.removeFromParent();
          else if (node.parent !== set.group) set.group.add(node);
        }
      });

      // Drop and read. What is wanted always fits, so what is not makes room for it.
      const wanted = live.map(() => new Set<number>());
      for (const { model, id } of want) wanted[model]?.add(id);
      const spare: { set: Set_; id: number; used: number }[] = [];
      let bytes = 0;
      const reads = new Set<Promise<ArrayBuffer>>();
      for (const set of sets.values()) {
        const i = live.findIndex((l) => l.set === set);
        for (const [id, held] of set.held) {
          const block = set.blocks?.[id];
          if (!block) continue;
          if (!wanted[i]?.has(id)) {
            if (held.read || held.ready || held.retry) {
              drop(set, id);
              continue;
            }
            spare.push({ set, id, used: shown.has(set.row.key) ? held.used : -1 });
          }
          bytes += cost(block);
          if (held.request) reads.add(held.request);
        }
      }
      // Children before parents, so that nothing kept loses what it falls back to.
      spare.sort((a, b) => a.used - b.used || b.id - a.id);
      const makeRoom = (more: number) => {
        while (bytes + more > room) {
          const i = spare.findIndex(
            ({ set, id }) => !set.blocks?.[id]?.children.some((c) => set.held.has(c)),
          );
          const [oldest] = i < 0 ? [] : spare.splice(i, 1);
          const block = oldest?.set.blocks?.[oldest.id];
          if (!oldest || !block) return false;
          drop(oldest.set, oldest.id);
          bytes -= cost(block);
        }
        return true;
      };
      makeRoom(0);
      let missing = 0;
      let free = (opening ? 0 : moving ? READS_MOVING : READS) - reads.size;
      const due = ({ model, id }: { model: number; id: number }) => {
        const held = live[model]?.set.held.get(id);
        return !held || (held.retry !== undefined && held.retry <= Date.now());
      };
      for (const pick of want) {
        const entry = live[pick.model];
        const block = entry?.blocks[pick.id];
        if (!entry || !block) continue;
        if (!entry.set.held.get(pick.id)?.node) missing++;
        if (free <= 0 || !due(pick)) continue;
        // Its neighbours are wanted too, or none of them is.
        const some: Block[] = [];
        for (const id of entry.blocks[block.parent]?.children ?? [0]) {
          const next = entry.blocks[id];
          const before = some.at(-1);
          if (!next) continue;
          if (
            due({ model: pick.model, id }) &&
            (!before || before.start + before.length === next.start)
          )
            some.push(next);
          else if (some.includes(block)) break;
          else some.splice(0, some.length, ...(due({ model: pick.model, id }) ? [next] : []));
        }
        for (const { id } of some)
          if (entry.set.held.has(id)) {
            drop(entry.set, id);
            bytes -= cost(entry.blocks[id] ?? block);
          }
        const more = some.reduce((sum, b) => sum + cost(b), 0);
        if (!makeRoom(more) && pick.id !== 0) continue;
        readSome(entry.set, some);
        bytes += more;
        free--;
      }
      stats.blocks = draw.map(({ model, id }) => `${String(model)}:${String(id)}`).join(" ");
      stats.blocksMb = (bytes / 2 ** 20).toFixed(1);
      stats.blocksHeld = coarser.toFixed(1);
      stats.blocksError = worst.toFixed(1);
      stats.blocksBusy = String(missing + live.filter(({ set }) => !set.held.get(0)?.node).length);
      return live.filter(({ set }) => set.held.get(0)?.node).map(({ set }) => set.row);
    },
    dispose() {
      disposed = true;
      clearTimeout(restTimer);
      canvas.removeEventListener("webglcontextlost", forget);
      canvas.removeEventListener("webglcontextrestored", restored);
      for (const key of [...sets.keys()]) remove(key);
      void loader?.then((l) => {
        l.closeTranscoder(renderer);
      });
    },
  };
}
export type BlockSets = ReturnType<typeof blockSets>;
