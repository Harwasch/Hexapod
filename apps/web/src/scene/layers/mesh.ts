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

// Enough parallel reads to fill a link without starving Photo. Bundled chunks share requests.
const CONCURRENT = 6;
const BUNDLED = 32;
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
  ): {
    node: T.Object3D;
    back(reason: "depth" | "stale"): void;
    /** On or off screen. A surface kept for another instant gives back what only drawing needs. */
    show?(on: boolean): void;
    /** Whether it would draw complete now, not grey where a photo is still to be chosen. */
    ready?(): boolean;
    dispose(): void;
  };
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

/** A Real chunk may split into multiple projection cells. Wait for all of
 * them, including those that still have photo selection work outstanding. */
export function afterDraw(root: T.Object3D, done: () => void) {
  let remaining = 0;
  root.traverse((node) => {
    if (!(node instanceof T.Mesh)) return;
    remaining++;
    const after = node.onAfterRender.bind(node);
    node.onAfterRender = function (...args) {
      node.onAfterRender = after;
      after(...args);
      if (--remaining === 0) done();
    };
  });
}

// Warm a replacement without drawing two coplanar surfaces into the same
// buffers. Capture only the original meshes, excluding later photo passes.
function stageReplacement(root: T.Object3D) {
  const restore: (() => void)[] = [];
  root.traverse((node) => {
    if (node instanceof T.Mesh) {
      const material = node.material as T.Material;
      const { colorWrite, depthWrite } = material;
      const { frustumCulled } = node;
      material.colorWrite = material.depthWrite = false;
      node.frustumCulled = false;
      node.userData.pick = false;
      restore.push(() => {
        material.colorWrite = colorWrite;
        material.depthWrite = depthWrite;
        node.frustumCulled = frustumCulled;
        node.userData.pick = true;
      });
    } else if (node instanceof T.LineSegments) {
      node.visible = false;
      restore.push(() => {
        node.visible = true;
      });
    }
  });
  return () => restore.forEach((fn) => fn());
}

export const mesh: Factory = (context) => meshWith(context, grey(context));

export interface MeshLayer extends Layer {
  /** Whether any live surfaces are drawn or waiting to load. */
  frame: (ms: number, build?: BuildCoverage) => boolean;
  leave: (id: string, stopped?: boolean) => void;
}

export function meshWith(
  { state, preview, chunk, invalidate, camera, lod, bytes, lodDeadline }: Context,
  skin: Skin,
): MeshLayer {
  // The coarse level shares the manifest's budget; finer levels get longer.
  const deadline = lodDeadline ?? Date.now() + LOD_FALLBACK_MS;
  const group = new T.Group();
  const surface = skin.surface.bind(skin);
  type Part = ReturnType<typeof surface>;
  interface Anchor {
    part: Part;
    box: T.Box3;
    drawn: boolean;
    previous?: Part;
    reveal?: () => void;
  }
  const anchors = new Map<string, Anchor>();
  const finished = new Set<string>();
  function drop(key: string) {
    incoming.delete(key);
    transient.delete(key);
    const anchor = anchors.get(key);
    anchor?.part.dispose();
    anchor?.previous?.dispose();
    anchors.delete(key);
    finished.delete(key);
  }
  function draw(
    key: string,
    geometry: T.BufferGeometry,
    color: number,
    pose?: number[],
    replaces = key,
  ) {
    const part = surface(geometry, color, pose);
    if (geometry.hasAttribute("uv")) part.back("depth");
    const old = anchors.get(replaces);
    // At most one displayed part and one candidate, even when culled for minutes.
    const previous = old?.previous ?? (old?.drawn ? old.part : undefined);
    if (old && old.part !== previous) old.part.dispose();
    anchors.delete(replaces);
    finished.delete(replaces);
    group.add(part.node);
    geometry.computeBoundingBox();
    part.node.updateMatrix();
    const box = (geometry.boundingBox ?? new T.Box3()).clone().applyMatrix4(part.node.matrix);
    const anchor: Anchor = { part, box, drawn: false, previous };
    if (previous) anchor.reveal = stageReplacement(part.node);
    anchors.set(key, anchor);
    afterDraw(part.node, () => {
      if (anchors.get(key) !== anchor) return;
      anchor.drawn = true;
      finished.add(key);
      invalidate();
    });
    if (held.has(key)) return;
    // A superseded candidate that never drew has no visible pixels to retain.
    for (const other of held.keys()) {
      const was = anchors.get(other);
      if (other !== key && was && !was.drawn && !was.previous && covers(was.box, box))
        release(other);
    }
  }
  function finishDraws() {
    // Stage waits on the preceding WebGL fence before starting this frame.
    for (const key of finished) {
      const anchor = anchors.get(key);
      if (!anchor) continue;
      if (anchor.previous) {
        anchor.reveal?.();
        anchor.reveal = undefined;
        anchor.previous.dispose();
        anchor.previous = undefined;
        invalidate();
      }
      if (held.has(key)) continue;
      for (const other of held.keys()) {
        const was = anchors.get(other);
        if (other !== key && was && covers(was.box, anchor.box)) release(other);
      }
    }
    finished.clear();
  }
  interface Read {
    version: number;
    abort: AbortController;
    result?: "loaded" | "failed";
  }
  const saved = new Map<string, Read>();
  let pending = 0;
  let closed = false;
  // Scene head when each packet arrived. Phone clocks cannot date a packet
  // relative to a build, and a packet can precede its durable row.
  const raw = new Map<string, number>();
  const held = new Map<
    string,
    { since: number; head: number; stopped: boolean; cancel: () => void }
  >();
  function hold(key: string, stopped = false) {
    const head = raw.get(key);
    if (head === undefined) return;
    raw.delete(key);
    // Wake the frame that ends the grace of a copy with no stored row.
    const grace = setTimeout(invalidate, GRACE_MS);
    held.set(key, {
      head,
      stopped,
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
    drop(key);
  }

  // Coarse first: the whole place at the lowest level in one read, then finer
  // levels replace it. Chunks committed after the manifest load individually.
  let covered = 0;
  let levels = 0;
  interface Level {
    drawn: boolean;
    dispose(): void;
    push(): void;
  }
  let coarse: Level | undefined;
  let lower: Level | undefined;
  // The whole-place level after a covered chunk changed: still drawn, behind,
  // until each replacement chunk draws or its revision cannot be loaded.
  let stale: Level | undefined;
  const lodAbort = new AbortController();
  const coveredVersions = new Set<number>();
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
      if (coarse?.drawn) {
        lower?.dispose();
        lower = coarse;
        lower.push();
      } else coarse?.dispose();
      group.add(node);
      const current: Level = {
        drawn: false,
        dispose() {
          parts.forEach((part) => part.dispose());
          node.removeFromParent();
        },
        push() {
          node.name = "lod-stale";
          for (const part of parts) part.back("stale");
        },
      };
      coarse = current;
      afterDraw(node, () => {
        current.drawn = true;
        invalidate();
      });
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

  const incoming = new Map<string, { packet: Chunk; stored: string }>();
  const transient = new Set<string>();
  function enqueue(id: string, packet: Chunk, preview: boolean) {
    if (closed || !packet.indices.length) return;
    const stored = "mesh:" + id + ":" + String(packet.anchor);
    const key = "\0live:" + id + ":" + String(packet.anchor);
    if (preview && (raw.has(key) || held.has(key) || saved.has(stored))) return;
    held.get(key)?.cancel();
    held.delete(key);
    raw.set(key, state.store.getState().version);
    if (preview) transient.add(key);
    else transient.delete(key);
    incoming.set(key, { packet, stored });
    invalidate();
  }
  function flush() {
    let count = 0;
    for (const [key, { packet, stored }] of incoming) {
      incoming.delete(key);
      saved.get(stored)?.abort.abort();
      saved.delete(stored);
      draw(key, triangles(packet), packet.color, undefined, anchors.has(stored) ? stored : key);
      if (++count === 4) break;
    }
    if (incoming.size) invalidate();
  }

  const where = new T.Vector3();
  return {
    group,
    frame(ms, build) {
      if (!group.visible) return group.children.length > 0 || incoming.size > 0;
      if (coarse?.drawn && lower) {
        lower.dispose();
        lower = undefined;
      }
      finishDraws();
      if (build) {
        // Discard covered packets even if they are still waiting for a frame.
        for (const [key, head] of raw) {
          if (head >= build.builtThrough(key)) continue;
          raw.delete(key);
          drop(key);
        }
      }
      flush();
      if (!ready) return group.children.length > 0 || incoming.size > 0;
      const rows = build?.live ?? state.at(ms).elements;
      // Bundles mix sensors. Keep the stale level behind the surviving
      // chunks until each has drawn or its read has failed.
      if (build && covered) fallback();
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
          (!raw.has(liveKey(e.id) ?? "") || transient.has(liveKey(e.id) ?? "")),
      );
      const persisted = rows.some((e) => e.layer === "mesh" && e.class === "chunk");
      // Keep depth behind the actual triangles, so each fragment yields
      // independently. Bound the live fallback even on a long recording.
      // Don't fetch every historical grid alongside a saved mesh on reload.
      const photos = rows.filter((e) => e.layer === "photo" && e.class === "keyframe");
      const grids =
        persisted || covered
          ? photos.filter((e) => saved.has(e.id)).slice(-12)
          : raw.size
            ? photos.slice(-12)
            : photos;
      const wanted = new Map([...chunks, ...grids].map((e) => [e.id, e]));
      const now = Date.now();
      const stored = held.size
        ? new Map(rows.filter((e) => e.layer === "mesh").map((e) => [e.id, e]))
        : undefined;
      for (const [key, { since, head, stopped }] of held) {
        const id = "mesh:" + key.slice("\0live:".length);
        const row = stored?.get(id);
        const drawn =
          anchors.get(id)?.drawn === true ||
          (!!row && (coarse?.drawn === true || lower?.drawn === true) && row.version <= covered);
        // Stop can return to a drawn build when there is no surviving stored
        // chunk. A disconnect alone still gets the full grace period.
        const through = build?.builtThrough(key) ?? 0;
        if (
          drawn ||
          head < through ||
          (!row && ((stopped && through > 0) || now - since >= GRACE_MS))
        )
          release(key);
      }
      for (const [id, job] of saved)
        if (wanted.get(id)?.version !== job.version) {
          job.abort.abort();
          // At the live head a queued replacement can take several frames.
          // Keep the old surface until draw swaps it. Never do this on rewind.
          if (
            ms === Infinity &&
            anchors.has(id) &&
            (wanted.get(id)?.layer === "mesh" || incoming.has(liveKey(id) ?? ""))
          )
            continue;
          saved.delete(id);
          drop(id);
        }
      if (
        stale &&
        rows.every((e) => {
          if (e.layer !== "mesh" || e.class !== "chunk") return true;
          if (anchors.get(liveKey(e.id) ?? "")?.drawn) return true;
          const job = saved.get(e.id);
          return (
            job?.version === e.version &&
            (job.result === "failed" || (job.result === "loaded" && anchors.get(e.id)?.drawn))
          );
        })
      ) {
        stale.dispose();
        lower?.dispose();
        lower = undefined;
        stale = undefined;
      }
      // Nearest first, so the view the user is looking at fills in first.
      const queue = Array.from(wanted.values()).filter(
        (e) => saved.get(e.id)?.version !== e.version,
      );
      const distance = (pose: number[]) =>
        where.fromArray(pose).distanceToSquared(camera.position) || 0;
      const limit = chunk ? BUNDLED : CONCURRENT;
      if (queue.length > limit - pending) queue.sort((a, b) => distance(a.pose) - distance(b.pose));
      for (const e of queue) {
        if (pending >= limit) break;
        const id = e.id;
        const abort = new AbortController();
        const job: Read = { version: e.version, abort };
        saved.set(id, job);
        pending++;
        void (chunk && e.layer === "mesh" ? chunk : preview)(e.version, abort.signal)
          .then((data) => {
            if (abort.signal.aborted) return;
            if (e.layer === "photo") draw(id, depthPatch(data).geometry, 0xb4c6d8, e.pose);
            else {
              const p = decode(new Uint8Array(data));
              if ((p.kind !== "add" && p.kind !== "update") || !p.indices.length) {
                job.result = "failed";
                return;
              }
              const key = liveKey(id);
              if (key && transient.delete(key)) {
                raw.delete(key);
                incoming.delete(key);
              }
              draw(id, triangles(p), p.color, e.pose, key && anchors.has(key) ? key : id);
              job.result = "loaded";
              if (key) release(key);
            }
          })
          .catch(() => {
            if (!abort.signal.aborted) job.result = "failed";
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
      enqueue(id, p, false);
    },
    previewMesh(id, p) {
      enqueue(id, p, true);
    },
    leave(id, stopped) {
      // No gap: each live copy goes only once its stored chunk is on screen.
      for (const key of raw.keys()) if (key.startsWith("\0live:" + id + ":")) hold(key, stopped);
      if (!closed) invalidate();
    },
    dispose() {
      closed = true;
      lodAbort.abort();
      coarse?.dispose();
      lower?.dispose();
      stale?.dispose();
      saved.forEach((job) => job.abort.abort());
      held.forEach((hold) => hold.cancel());
      held.clear();
      for (const key of anchors.keys()) drop(key);
      incoming.clear();
      skin.dispose?.();
    },
  };
}
