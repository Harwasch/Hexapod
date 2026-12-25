import type * as LiveSpark from "../../view/liveSpark";
import { Group, Vector3 } from "three";
import type { SparkRenderer, SplatMesh } from "@sparkjsdev/spark";
import type { Snapshot } from "../store";
import type { Factory } from "./layer";
import { projection } from "./patch";
import { splatCut } from "./splatCut";

type Element = Snapshot["elements"][number];
type Patch = Awaited<ReturnType<typeof projection>>;
interface Item {
  version: number;
  /** Longest edge requested, 0 for the full-resolution keyframe. */
  max: number;
  dispose: () => void;
  patch?: Patch;
  tile?: SplatMesh;
  fade?: number;
}

// Thumbnails are small, so fetch many at once. Full frames refine slowly.
const COARSE = 6;
const FINE = 2;

export const photo: Factory = ({ state, preview, renderer, invalidate, camera, lod, cutaway }) => {
  const group = new Group();
  // Wait for the manifest before choosing a size, so nothing is read twice.
  let photoMax: number | undefined;
  let ready = !lod;
  void lod
    ?.then((manifest) => {
      photoMax = manifest?.photoMax ?? undefined;
    })
    .catch(() => undefined)
    .finally(() => {
      ready = true;
      invalidate();
    });
  const stats = renderer.domElement.dataset;
  const loaded = new Map<string, Item>();
  const loading = new Map<
    string,
    { version: number; max: number; abort: AbortController; spz: boolean }
  >();
  const failed = new Map<string, number>();
  // Keep the decision after a drawn tile releases its photo textures. A seek
  // or a new photo revision must never inherit another revision's decision.
  const corrected = new Map<number, boolean>();
  const where = new Vector3();
  let library: Promise<typeof LiveSpark> | undefined;
  const streaming = () => (library ??= import("../../view/liveSpark"));
  let spark: SparkRenderer | undefined;
  let settled: typeof LiveSpark.sparkSettled;
  let closed = false;
  let retry: ReturnType<typeof setTimeout> | undefined;
  const cutSplats = splatCut(group, cutaway, invalidate, stats);

  function drawn() {
    if (!spark) return;
    stats.splatSettled = String(settled(spark));
    if (!spark.activeSplats) return;
    if (!stats.splatAt) {
      stats.splatAt = String(Date.now());
      stats.firstSplats = String(spark.activeSplats);
    }
    stats.splats = String(spark.activeSplats);
    const visible = new Set(spark.display.mapping.filter((m) => m.count > 0).map((m) => m.node));
    stats.tiles = String(visible.size);
    for (const item of loaded.values()) {
      if (item.tile && visible.has(item.tile) && item.fade === undefined) {
        item.fade = performance.now();
        invalidate();
      }
    }
  }

  async function load(e: Element, signal: AbortSignal, max: number): Promise<Item> {
    const data = await (max ? preview(e.version, signal, max) : preview(e.version, signal));
    signal.throwIfAborted();
    const version = e.version;
    if (e.class === "keyframe") {
      const patch = await projection(data, e.pose);
      cutaway?.apply(patch.mesh.material);
      group.userData.thumbnails = Number(group.userData.thumbnails ?? 0) + (max ? 1 : 0);
      stats.photoLevel = max ? "coarse" : "full";
      patch.mesh.onAfterRender = () => {
        if (!stats.photoAt && patch.mesh.geometry.index?.count) stats.photoAt = String(Date.now());
        // The first tile usually follows within a second. Fetch Spark now that
        // a photo is on screen, never while the first photo still loads.
        if (!library) void streaming().catch(() => undefined);
      };
      return {
        version,
        max,
        patch,
        dispose() {
          group.remove(patch.mesh);
          patch.dispose();
        },
      };
    }
    const { consoleSpark, consoleSplat, sparkSettled } = await streaming();
    signal.throwIfAborted();
    if (!spark) {
      settled = sparkSettled;
      spark = consoleSpark(renderer, "full");
      spark.onDirty = invalidate;
      spark.onAfterRender = drawn;
      group.add(spark);
      cutSplats.start();
    }
    const tile = consoleSplat(new Uint8Array(data), "full");
    try {
      await tile.initialized;
    } catch (error) {
      tile.dispose();
      throw error;
    }
    return {
      version,
      max: 0,
      tile,
      dispose() {
        group.remove(tile);
        tile.dispose();
      },
    };
  }

  const key = (e: Element, max: number) => String(e.version) + "@" + String(max);
  function start(e: Element, max: number) {
    const abort = new AbortController();
    loading.set(e.id, { version: e.version, max, abort, spz: e.class === "spz" });
    void load(e, abort.signal, max)
      .then((item) => {
        if (abort.signal.aborted) {
          item.dispose();
          return;
        }
        loaded.get(e.id)?.dispose();
        loaded.set(e.id, item);
        if (item.patch) {
          corrected.set(item.version, item.patch.stale);
          group.add(item.patch.mesh);
        }
        if (item.tile) group.add(item.tile);
        failed.delete(key(e, max));
      })
      .catch(() => {
        if (abort.signal.aborted) return;
        // Keep the previous revision on screen during a transient fetch failure.
        failed.set(key(e, max), Date.now() + 3000);
        retry ??= setTimeout(() => {
          retry = undefined;
          invalidate();
        }, 3100);
      })
      .finally(() => {
        loading.delete(e.id);
        if (!closed) invalidate();
      });
  }

  return {
    group,
    frame(ms) {
      if (!group.visible) return;
      const rows = state.at(ms).elements.filter((e) => e.layer === "photo");
      const photos = new Map(rows.filter((e) => e.class === "keyframe").map((e) => [e.id, e]));
      const current = new Set([...photos.values()].map((e) => e.version));
      for (const version of corrected.keys()) if (!current.has(version)) corrected.delete(version);
      const coarse = photoMax ?? 0;
      const covered = new Map<string, number | undefined>();
      const tiles = rows.filter((tile) => {
        if (tile.class !== "spz") return false;
        const refs = tile.evidenceRefs.flatMap((id) => photos.get(id) ?? []);
        if (refs.some((e) => corrected.get(e.version))) return false;
        if (!refs.every((e) => corrected.has(e.version))) {
          // With no drawable photo, keep an existing tile or fall back to it
          // after failed reads. Never fade or stop retrying those photos.
          return loaded.has(tile.id) || refs.every((e) => failed.has(key(e, coarse)));
        }
        const item = loaded.get(tile.id);
        const fade = item?.version === tile.version ? item.fade : undefined;
        for (const e of refs) {
          if (!covered.has(e.id) || fade !== undefined) covered.set(e.id, fade);
        }
        return true;
      });
      const wanted = new Map(tiles.map((e) => [e.id, e]));
      let patches = 0;
      for (const row of rows) {
        if (row.class !== "keyframe") continue;
        const item = loaded.get(row.id);
        const fade = covered.get(row.id);
        // Late joiners skip photos whose tile is already on screen. Until a
        // tile draws, its photos stay, so a slow or failed tile hides nothing.
        if (fade !== undefined && !item && !loading.has(row.id)) continue;
        const opacity =
          fade === undefined
            ? 1
            : window.matchMedia?.("(prefers-reduced-motion: reduce)").matches
              ? 0
              : Math.max(0, 1 - (performance.now() - fade) / 550);
        if (opacity === 0) continue;
        if (item?.patch) {
          item.patch.mesh.material.opacity = opacity;
          patches++;
          if (opacity < 1) invalidate();
        }
        wanted.set(row.id, row);
      }
      stats.patches = String(patches);
      for (const [id, item] of loaded) {
        if (!wanted.has(id)) {
          item.dispose();
          loaded.delete(id);
        }
      }
      for (const [id, request] of loading) {
        if (wanted.get(id)?.version !== request.version) request.abort.abort();
      }
      if (ready) {
        // Coarse photos everywhere first, then tiles, then full frames for
        // photos no tile replaces. Nearest the camera first within each pass.
        const distance = (e: Element) =>
          where.fromArray(e.pose).distanceToSquared(camera.position) || 0;
        const passes: [Element[], number, number][] = [];
        const missing: Element[] = [];
        const sharpen: Element[] = [];
        const splats: Element[] = [];
        for (const e of wanted.values()) {
          if (loading.has(e.id)) continue;
          const item = loaded.get(e.id);
          if (e.class === "spz") {
            if (item?.version !== e.version) splats.push(e);
          } else if (item?.version !== e.version) missing.push(e);
          else if (item.max && !covered.has(e.id)) sharpen.push(e);
        }
        passes.push([missing, coarse, COARSE], [splats, 0, FINE]);
        if (!missing.some((e) => !failed.has(key(e, coarse)))) passes.push([sharpen, 0, FINE]);
        // Tiles count only tiles in flight. A scan's stream of new photos kept
        // two or more coarse reads open and held its first tile for seconds.
        const busy = (list: Element[]) =>
          list === splats
            ? [...loading.values()].filter((request) => request.spz).length
            : loading.size;
        for (const [list, max, limit] of passes) {
          list.sort((a, b) => distance(a) - distance(b));
          for (const e of list) {
            if (busy(list) >= limit) break;
            if ((failed.get(key(e, max)) ?? 0) > Date.now()) continue;
            start(e, max);
          }
        }
      }
      if (!tiles.length) {
        stats.splats = "0";
        stats.tiles = "0";
      }
    },
    async dispose() {
      closed = true;
      cutSplats.dispose();
      clearTimeout(retry);
      for (const request of loading.values()) request.abort.abort();
      if (spark) {
        spark.onDirty = undefined;
        const { quiesceSpark } = await streaming();
        await quiesceSpark(spark);
        spark.dispose();
      }
      loaded.forEach((item) => item.dispose());
    },
  };
};
