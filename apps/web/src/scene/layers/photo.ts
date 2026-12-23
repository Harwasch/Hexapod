import type * as LiveSpark from "../../view/liveSpark";
import { Group, Vector3 } from "three";
import type { SparkRenderer, SplatMesh } from "@sparkjsdev/spark";
import type { Snapshot } from "../store";
import type { Factory } from "./layer";
import { projection } from "./patch";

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
  const loading = new Map<string, { version: number; max: number; abort: AbortController }>();
  const failed = new Map<string, number>();
  // Per tile revision: may it replace its photos? Settled once all of them loaded.
  const verdicts = new Map<string, boolean>();
  const where = new Vector3();
  let library: Promise<typeof LiveSpark> | undefined;
  const streaming = () => (library ??= import("../../view/liveSpark"));
  let spark: SparkRenderer | undefined;
  let closed = false;
  let retry: ReturnType<typeof setTimeout> | undefined;

  function drawn() {
    if (!spark?.activeSplats) return;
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
    const { consoleSpark, consoleSplat } = await streaming();
    signal.throwIfAborted();
    if (!spark) {
      spark = consoleSpark(renderer, "full");
      spark.onDirty = invalidate;
      spark.onAfterRender = drawn;
      group.add(spark);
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
    loading.set(e.id, { version: e.version, max, abort });
    void load(e, abort.signal, max)
      .then((item) => {
        if (abort.signal.aborted) {
          item.dispose();
          return;
        }
        loaded.get(e.id)?.dispose();
        loaded.set(e.id, item);
        if (item.patch) group.add(item.patch.mesh);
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
      const photos = new Set(rows.filter((e) => e.class === "keyframe").map((e) => e.id));
      // A tile fitted from photos the API had to correct on read (old video
      // keyframes, turned and clipped) keeps their error: those photos stay.
      // Decide once every photo it covers has loaded, coarse or full.
      const trusted = (tile: Element) => {
        const id = key(tile, 0);
        const known = verdicts.get(id);
        if (known !== undefined || !tile.evidenceRefs.some((r) => photos.has(r)))
          return known ?? true;
        const refs = tile.evidenceRefs
          .filter((r) => photos.has(r))
          .map((r) => loaded.get(r)?.patch);
        if (refs.some((p) => p?.stale)) verdicts.set(id, false);
        else if (refs.every(Boolean)) verdicts.set(id, true);
        return verdicts.get(id) ?? false;
      };
      const tiles = rows.filter((e) => e.class === "spz" && trusted(e));
      const covered = new Map<string, number | undefined>();
      for (const tile of tiles) {
        const fade = loaded.get(tile.id)?.fade;
        for (const id of tile.evidenceRefs) covered.set(id, fade);
      }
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
        const coarse = photoMax ?? 0;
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
        if (!missing.length) passes.push([sharpen, 0, FINE]);
        for (const [list, max, limit] of passes) {
          list.sort((a, b) => distance(a) - distance(b));
          for (const e of list) {
            if (loading.size >= limit) break;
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
