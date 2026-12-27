import * as T from "three";
import { decode } from "@twin/live";
import type { Context, Factory, Layer } from "./layer";
import type { BuildCoverage } from "./meshLod";
import { depthPatch } from "./patch";
import { LOD_FALLBACK_MS, meshBundle, type Chunk } from "../lod";

function triangles(p: Chunk) {
  if (!p.values.every(Number.isFinite)) throw Error("Invalid mesh");
  const geometry = new T.BufferGeometry();
  geometry.setAttribute("position", new T.Float32BufferAttribute(p.values, 3));
  geometry.setIndex(p.indices);
  return geometry;
}

/** Proposed persisted chunk ID `mesh:<sensor>:<anchor>`, matching the room key. */
function liveKey(id: string) {
  const [kind, sensor, anchor] = id.split(":");
  return kind === "mesh" && sensor && anchor ? "\0live:" + sensor + ":" + anchor : undefined;
}

// Enough parallel reads to fill a link without starving Photo.
const CONCURRENT = 6;
// A live copy whose phone left or removed it stays drawn until the stored chunk
// for the same anchor draws, or until another drawn chunk covers most of it.
// A big scan's round-robin takes tens of seconds to resend a batch, so there is
// no time limit while the stored head has the anchor. With no such row (a real
// merge) and nothing drawn over it, it goes after GRACE_MS.
const GRACE_MS = 60000;
/** Share of a held chunk's box a newly drawn chunk must cover to replace it. */
const REPLACES = 0.5;
const PAD = 0.02;

function covers(held: T.Box3, next: T.Box3) {
  const a = held.clone().expandByScalar(PAD);
  const b = next.clone().expandByScalar(PAD);
  const both = a.clone().intersect(b);
  if (both.isEmpty()) return false;
  const volume = (box: T.Box3) => {
    const size = box.getSize(new T.Vector3());
    return size.x * size.y * size.z;
  };
  return volume(both) >= REPLACES * volume(a);
}

/** How one layer draws mesh surfaces: Shape's grey wireframe, or Real's projected photos. */
export interface Skin {
  /** A surface in chunk coordinates placed at `pose`, with `userData.pick` on its meshes. */
  surface(
    geometry: T.BufferGeometry,
    color: number,
    pose?: number[],
  ): { node: T.Object3D; back(): void; dispose(): void };
  dispose?(): void;
}

/** Shape: flat-shaded grey surfaces with a faint wireframe. */
export function grey({ cutaway }: Pick<Context, "cutaway">): Skin {
  const edgeMaterial = new T.LineBasicMaterial({
    color: 0xf9faff,
    transparent: true,
    opacity: 0.22,
    depthWrite: false,
  });
  cutaway?.apply(edgeMaterial, true);
  return {
    surface(geometry, color, pose) {
      const material = new T.MeshStandardMaterial({
        color: color || 0xe9edf2,
        side: T.DoubleSide,
        flatShading: true,
        roughness: 0.95,
        polygonOffset: true,
        polygonOffsetFactor: 1,
        polygonOffsetUnits: 1,
      });
      cutaway?.apply(material);
      const node = new T.Mesh(geometry, material);
      node.userData.pick = true;
      if (pose) {
        node.position.fromArray(pose);
        node.quaternion.fromArray(pose, 3).normalize();
      }
      const wire = new T.LineSegments(new T.WireframeGeometry(geometry), edgeMaterial);
      node.add(wire);
      return {
        node,
        back() {
          // A stale coarse level sits behind the chunks replacing it.
          material.polygonOffsetFactor = material.polygonOffsetUnits = 4;
        },
        dispose() {
          node.removeFromParent();
          geometry.dispose();
          material.dispose();
          wire.geometry.dispose();
        },
      };
    },
    dispose() {
      edgeMaterial.dispose();
    },
  };
}

export const mesh: Factory = (context) => meshWith(context, grey(context));

interface MeshLayer extends Layer {
  /** Whether any live surfaces are drawn or waiting to load. */
  frame: (ms: number, build?: BuildCoverage) => boolean;
}

export function meshWith(
  { state, preview, invalidate, camera, lod, bytes, lodDeadline }: Context,
  skin: Skin,
): MeshLayer {
  // The coarse level shares the manifest's budget; finer levels get longer.
  const deadline = lodDeadline ?? Date.now() + LOD_FALLBACK_MS;
  const group = new T.Group();
  const anchors = new Map<string, () => void>();
  const surface = skin.surface.bind(skin);
  const boxes = new Map<string, T.Box3>();
  function draw(key: string, geometry: T.BufferGeometry, color: number, pose?: number[]) {
    const part = surface(geometry, color, pose);
    anchors.get(key)?.();
    group.add(part.node);
    anchors.set(key, () => {
      part.dispose();
      boxes.delete(key);
    });
    geometry.computeBoundingBox();
    part.node.updateMatrix();
    const box = (geometry.boundingBox ?? new T.Box3()).clone().applyMatrix4(part.node.matrix);
    boxes.set(key, box);
    // A batch drawn over a held copy replaces it, whatever its anchor.
    for (const other of held.keys()) {
      const was = boxes.get(other);
      if (other !== key && was && covers(was, box)) release(other);
    }
  }
  const saved = new Map<string, { version: number; abort: AbortController }>();
  let pending = 0;
  let closed = false;
  // Scene head when each packet arrived. Phone clocks cannot date a packet
  // relative to a build, and a packet can precede its durable row.
  const raw = new Map<string, number>();
  const held = new Map<string, { since: number; head: number; cancel: () => void }>();
  function hold(key: string) {
    const head = raw.get(key);
    if (head === undefined || !raw.delete(key) || !anchors.has(key)) return;
    // Wake the frame that ends the grace of a copy with no stored row.
    const grace = setTimeout(invalidate, GRACE_MS);
    held.set(key, {
      head,
      since: Date.now(),
      cancel() {
        clearTimeout(grace);
      },
    });
  }
  function release(key: string) {
    const hold = held.get(key);
    if (!hold) return;
    hold.cancel();
    held.delete(key);
    anchors.get(key)?.();
    anchors.delete(key);
  }

  // Coarse first: the whole place at the lowest level in one read, then finer
  // levels replace it. Chunks committed after the manifest load individually.
  let covered = 0;
  let levels = 0;
  let coarse: { dispose: () => void; push: () => void } | undefined;
  // The whole-place level after a covered chunk changed: still drawn, behind,
  // until every chunk it stood for is on screen on its own.
  let stale: { dispose: () => void; push: () => void } | undefined;
  const lodAbort = new AbortController();
  const coveredVersions = new Set<number>();
  // Chunk revisions on screen (or given up on), for the stale level's swap.
  const shown = new Map<string, number>();
  function fallback() {
    lodAbort.abort();
    if (coarse) {
      stale?.dispose();
      stale = coarse;
      coarse = undefined;
      stale.push();
    }
    covered = 0;
    group.userData.lod = 0;
    if (!closed) invalidate();
  }
  async function refine() {
    const manifest = await lod;
    if (!manifest || !bytes || closed) return;
    const ordered = [...manifest.mesh].sort((a, b) => a.level - b.level);
    if (!ordered.length) return;
    covered = manifest.version;
    for (const e of state.at(Infinity).elements)
      if (e.layer === "mesh" && e.class === "chunk" && e.version <= covered)
        coveredVersions.add(e.version);
    invalidate();
    for (const level of ordered) {
      const wait = levels ? 15000 : Math.max(0, deadline - Date.now());
      const timeout = new AbortController();
      const timer = setTimeout(() => timeout.abort(), wait);
      const signal = AbortSignal.any([lodAbort.signal, timeout.signal]);
      const data = await bytes(level.path, signal).finally(() => clearTimeout(timer));
      if (closed || lodAbort.signal.aborted) return;
      const node = new T.Group();
      node.name = "lod";
      const parts = meshBundle(data).map((p) => surface(triangles(p), p.color));
      if (!parts.length) throw Error("Empty mesh level");
      for (const part of parts) node.add(part.node);
      coarse?.dispose();
      group.add(node);
      coarse = {
        dispose() {
          parts.forEach((part) => part.dispose());
          node.removeFromParent();
        },
        push() {
          node.name = "lod-stale";
          for (const part of parts) part.back();
        },
      };
      levels++;
      group.userData.lod = levels;
      invalidate();
    }
  }
  // Hold chunk reads until the manifest answers, so nothing is read twice.
  let ready = !lod;
  void lod
    ?.catch(() => null)
    .finally(() => {
      ready = true;
      if (!closed) invalidate();
    });
  void refine().catch(() => {
    // Keep a usable coarse level if a later refinement fails.
    if (!coarse) fallback();
  });

  const where = new T.Vector3();
  return {
    group,
    frame(ms, build) {
      if (!group.visible || !ready) return group.children.length > 0;
      const rows = build?.live ?? state.at(ms).elements;
      if (build) {
        // Whole-place bundles mix sensors. The finished build now provides
        // the fallback surface while surviving chunks load individually.
        if (covered) fallback();
        stale?.dispose();
        stale = undefined;
        for (const [key, head] of raw) {
          if (head >= build.builtThrough(key)) continue;
          raw.delete(key);
          anchors.get(key)?.();
          anchors.delete(key);
        }
      }
      if (covered) {
        // A whole-place packet has no sensor IDs. If any covered anchor
        // disappears or is restored, redraw the surviving revisions separately.
        const inputs = rows.filter(
          (e) => e.layer === "mesh" && e.class === "chunk" && e.version <= covered,
        );
        if (
          inputs.length !== coveredVersions.size ||
          inputs.some((e) => !coveredVersions.has(e.version))
        )
          fallback();
      }
      const chunks = rows.filter(
        (e) =>
          e.layer === "mesh" &&
          e.class === "chunk" &&
          (!covered || e.version > covered) &&
          !raw.has(liveKey(e.id) ?? ""),
      );
      const persisted = rows.some((e) => e.layer === "mesh" && e.class === "chunk");
      // Use measured depth surfaces for older scans with no anchor archive.
      const wanted = new Map(
        (raw.size || persisted || covered
          ? chunks
          : rows.filter((e) => e.layer === "photo" && e.class === "keyframe")
        ).map((e) => [e.id, e]),
      );
      const now = Date.now();
      const stored = held.size
        ? new Map(rows.filter((e) => e.layer === "mesh").map((e) => [e.id, e]))
        : undefined;
      for (const [key, { since, head }] of held) {
        const id = "mesh:" + key.slice("\0live:".length);
        const row = stored?.get(id);
        const drawn = anchors.has(id) || (!!row && !!coarse && row.version <= covered);
        if (drawn || (build && head < build.builtThrough(key)) || (!row && now - since >= GRACE_MS))
          release(key);
      }
      for (const [id, job] of saved)
        if (wanted.get(id)?.version !== job.version) {
          job.abort.abort();
          // At the live head a queued replacement can take several frames.
          // Keep the old surface until draw swaps it. Never do this on rewind.
          if (ms === Infinity && wanted.get(id)?.layer === "mesh" && anchors.has(id)) continue;
          saved.delete(id);
          shown.delete(id);
          anchors.get(id)?.();
          anchors.delete(id);
        }
      if (
        stale &&
        [...wanted.values()].every(
          (e) => shown.get(e.id) === e.version || raw.has(liveKey(e.id) ?? ""),
        )
      ) {
        stale.dispose();
        stale = undefined;
      }
      // Nearest first, so the view the user is looking at fills in first.
      const queue = Array.from(wanted.values()).filter(
        (e) => saved.get(e.id)?.version !== e.version,
      );
      const distance = (pose: number[]) =>
        where.fromArray(pose).distanceToSquared(camera.position) || 0;
      if (queue.length > CONCURRENT - pending)
        queue.sort((a, b) => distance(a.pose) - distance(b.pose));
      for (const e of queue) {
        if (pending >= CONCURRENT) break;
        const id = e.id;
        const abort = new AbortController();
        saved.set(id, { version: e.version, abort });
        pending++;
        void preview(e.version, abort.signal)
          .then((data) => {
            if (abort.signal.aborted) return;
            shown.set(id, e.version);
            if (e.layer === "photo") draw(id, depthPatch(data).geometry, 0xb4c6d8, e.pose);
            else {
              const p = decode(new Uint8Array(data));
              if ((p.kind !== "add" && p.kind !== "update") || !p.indices.length) return;
              draw(id, triangles(p), p.color, e.pose);
              const key = liveKey(id);
              if (key) release(key);
            }
          })
          .catch(() => {
            /* A corrupt revision must not break the remaining anchors. */
            if (!abort.signal.aborted) shown.set(id, e.version);
          })
          .finally(() => {
            pending--;
            if (!closed) invalidate();
          });
      }
      return wanted.size > 0 || group.children.length > 0;
    },
    packet(id, p) {
      if (!("anchor" in p)) return;
      const key = "\0live:" + id + ":" + String(p.anchor);
      if (p.kind === "remove") {
        hold(key);
        if (!closed) invalidate();
        return;
      }
      release(key);
      // The room copy is newer than the saved revision of the same anchor.
      const stored = "mesh:" + id + ":" + String(p.anchor);
      anchors.get(stored)?.();
      anchors.delete(stored);
      saved.get(stored)?.abort.abort();
      saved.delete(stored);
      raw.set(key, state.store.getState().version);
      draw(key, triangles(p), p.color);
    },
    leave(id) {
      // No gap: each live copy goes only once its stored chunk is on screen.
      for (const key of raw.keys()) if (key.startsWith("\0live:" + id + ":")) hold(key);
      if (!closed) invalidate();
    },
    dispose() {
      closed = true;
      lodAbort.abort();
      coarse?.dispose();
      stale?.dispose();
      saved.forEach((job) => job.abort.abort());
      held.forEach((hold) => hold.cancel());
      held.clear();
      anchors.forEach((remove) => remove());
      anchors.clear();
      skin.dispose?.();
    },
  };
}
