import { Vector2, type Camera } from "three";
import { appeared, memory, type Snapshot } from "../store";
import { cutaway } from "../cutaway";
import { publisher } from "../placeScenes/shown";
import { gpuBytes, gpuCap } from "../gpuMemory";
import type { Context } from "../layers/layer";
import { models } from "../layers/models";
import { lodRows, release, type LodRow } from "../layers/meshLod";
import { realPast } from "../layers/real";
import { roomBounds } from "./bounds";

export interface Instant {
  t: number;
  snapshot: Snapshot;
}

/** Rank whole levels within a scan, so a second scan can start at a different LOD. */
function levels(rows: LodRow[]) {
  const scans = new Map<string, Map<number, LodRow[]>>();
  for (const row of rows) {
    const id = publisher(row.id) ?? "";
    const scan = scans.get(id) ?? new Map<number, LodRow[]>();
    const tiles = scan.get(row.lod) ?? [];
    tiles.push(row);
    scan.set(row.lod, tiles);
    scans.set(id, scan);
  }
  const result: LodRow[][] = [];
  for (const scan of scans.values()) {
    [...scan]
      .sort(([a], [b]) => a - b)
      .forEach(([, tiles], i) => {
        (result[i] ??= []).push(...tiles);
      });
  }
  return result;
}

// A history stretch includes older and future revisions too.
function at({ t, snapshot }: Instant) {
  const rows = lodRows(snapshot.elements).filter(
    ({ element }) =>
      appeared(element) <= t && (!element.supersededAt || t < Date.parse(element.supersededAt)),
  );
  return levels(rows);
}

function limit(instant: Instant, rows: LodRow[][], detail: number) {
  const omit = new Set(
    rows
      .slice(detail)
      .flat()
      .map((row) => row.element),
  );
  if (!omit.size) return instant;
  const { snapshot } = instant;
  const elements = snapshot.elements.filter((element) => !omit.has(element));
  return { ...instant, snapshot: { ...snapshot, elements } };
}

/** Estimate the decoded geometry and textures of both dates from the open place. */
function fit(context: Context, left: Instant, right: Instant) {
  const cap = context.gpu?.cap ?? gpuCap();
  const small = cap <= 640 * 2 ** 20;
  const live = context.models;
  const costs = new Map<string, number>();
  const byLevel = new Map<number, number>();
  const cached: LodRow[] = [];
  let held = 0;
  for (const { row, node } of live?.tiles.values() ?? []) {
    const size = gpuBytes(node);
    costs.set(row.key, size);
    byLevel.set(row.lod, Math.max(byLevel.get(row.lod) ?? 0, size));
    cached.push(row);
    held += size;
  }
  // Keep room for the rest of the scene. With no comparable tile yet, allow
  // only the coarsest complete level. Both dates advance together.
  const reserve = Math.max(0, (context.gpu?.used() ?? 0) - held);
  const a = at(left);
  const b = at(right);
  const cost = (rows: LodRow[] = []) =>
    rows.reduce((n, row) => n + (costs.get(row.key) ?? byLevel.get(row.lod) ?? cap), 0);
  let detail = 1;
  let used = cost(a[0]) + cost(b[0]);
  while (!small && detail < Math.max(a.length, b.length)) {
    const extra = cost(a[detail]) + cost(b[detail]);
    if (reserve + held + used + extra > cap) break;
    used += extra;
    detail++;
  }

  // The stage suspends Photo while comparing. Discard hidden detail first.
  // On phones also stay within the original model's footprint where possible.
  if (live) {
    for (const abort of live.reads.values()) abort.abort();
    const remaining = levels(cached);
    const budget = small ? Math.min(held, cap - reserve) : cap - reserve;
    while (remaining.length && ((small && remaining.length > 1) || held + used > budget)) {
      for (const row of remaining.pop() ?? []) {
        const tile = live.tiles.get(row.key);
        if (!tile) continue;
        held -= gpuBytes(tile.node);
        release(tile.node);
        live.tiles.delete(row.key);
        live.drawn.delete(row.key);
      }
    }
  }
  return [limit(left, a, detail), limit(right, b, detail)] as const;
}

/** Independent scene graphs. Sharing the live cache would reparent its meshes. */
function side(context: Context, { t, snapshot }: Instant) {
  const state = memory();
  state.store.setState({ review: snapshot, scans: snapshot.scans ?? [] });
  const cache = models();
  const walls = cutaway();
  const photo = realPast({ ...context, state, models: cache, cutaway: walls });
  const bounds = roomBounds();
  return {
    draw(camera: Camera, cut: boolean) {
      photo.frame(t);
      if (cut) walls.update(true, camera.position, bounds({ Photo: photo, Mesh: photo.shape }));
      else walls.update(false, camera.position, null);
      context.renderer.render(photo.group, camera);
      let visible = false;
      photo.group.traverseVisible((node) => {
        if (node.userData.pick) visible = true;
      });
      return visible;
    },
    bytes: () => gpuBytes(photo.group),
    dispose() {
      for (const read of cache.reads.values()) read.abort();
      photo.dispose();
      for (const { node } of cache.tiles.values()) release(node);
      cache.tiles.clear();
    },
  };
}

/** Both dates use the full viewport and the same camera. Only the scissor changes. */
export function comparison(context: Context, left: Instant, right: Instant) {
  const [earlier, later] = fit(context, left, right);
  const a = side(context, earlier),
    b = side(context, later);
  const { renderer, invalidate } = context;
  const size = new Vector2();
  let split = 0.5;
  return {
    split(percent: number) {
      split = percent / 100;
      invalidate();
    },
    render(camera: Camera, cut: boolean) {
      const { x: w, y: h } = renderer.getSize(size);
      const x = Math.round(w * split);
      renderer.setScissorTest(true);
      try {
        renderer.setScissor(0, 0, x, h);
        const first = a.draw(camera, cut);
        renderer.setScissor(x, 0, w - x, h);
        const second = b.draw(camera, cut);
        renderer.domElement.dataset.compare = first && second ? "ready" : "waiting";
      } finally {
        renderer.setScissorTest(false);
      }
    },
    bytes: () => a.bytes() + b.bytes(),
    dispose() {
      a.dispose();
      b.dispose();
      delete renderer.domElement.dataset.compare;
    },
  };
}
