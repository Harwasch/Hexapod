import type * as LiveSpark from "../../view/liveSpark";
import { Group } from "three";
import type { SparkRenderer, SplatMesh } from "@sparkjsdev/spark";
import type { Snapshot } from "../store";
import type { Factory } from "./layer";
import { projection } from "./patch";

type Element = Snapshot["elements"][number];
type Patch = Awaited<ReturnType<typeof projection>>;
interface Item {
  version: number;
  dispose: () => void;
  patch?: Patch;
  tile?: SplatMesh;
  fade?: number;
}

export const photo: Factory = ({ state, preview, renderer, invalidate }) => {
  const group = new Group();
  const stats = renderer.domElement.dataset;
  const loaded = new Map<string, Item>();
  const loading = new Map<string, { version: number; abort: AbortController }>();
  const failed = new Map<number, number>();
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

  async function load(e: Element, signal: AbortSignal): Promise<Item> {
    const data = await preview(e.version, signal);
    signal.throwIfAborted();
    const version = e.version;
    if (e.class === "keyframe") {
      const patch = await projection(data, e.pose);
      patch.mesh.onAfterRender = () => {
        if (!stats.photoAt && patch.mesh.geometry.index?.count) stats.photoAt = String(Date.now());
      };
      return {
        version,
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
      tile,
      dispose() {
        group.remove(tile);
        tile.dispose();
      },
    };
  }

  function start(e: Element) {
    const abort = new AbortController();
    loading.set(e.id, { version: e.version, abort });
    void load(e, abort.signal)
      .then((item) => {
        if (abort.signal.aborted) {
          item.dispose();
          return;
        }
        loaded.get(e.id)?.dispose();
        loaded.set(e.id, item);
        if (item.patch) group.add(item.patch.mesh);
        if (item.tile) group.add(item.tile);
        failed.delete(e.version);
      })
      .catch(() => {
        if (abort.signal.aborted) return;
        // Keep the previous revision on screen during a transient fetch failure.
        failed.set(e.version, Date.now() + 3000);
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
      const tiles = rows.filter((e) => e.class === "spz");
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
        // Late joiners only need the SPZ for completed batches.
        if (covered.has(row.id) && !item && !loading.has(row.id)) continue;
        const fade = covered.get(row.id);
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
      for (const e of wanted.values()) {
        if (loading.size >= 2) break;
        if (loaded.get(e.id)?.version === e.version || loading.has(e.id)) continue;
        if ((failed.get(e.version) ?? 0) > Date.now()) continue;
        start(e);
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
