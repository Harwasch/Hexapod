import * as T from "three";
import { decode } from "@twin/live";
import type { Cutaway } from "../cutaway";
import type { Triangle } from "./layer";
import { onPath, type Mark } from "../path";
import { occupancy, trim, type Keys, type Look } from "./occupancy";
import { depthGrid } from "./patch";

interface Still {
  ms: number;
  pose: number[];
  k: [number, number, number, number];
  jpeg: string;
}
interface Half {
  depth?: number[];
  still?: Still;
}
interface Scan {
  sensorId?: string | null;
  id: string;
  pose: number[];
  result: string;
  placement?: string;
  stoppedAt?: string | null;
}
interface Session {
  sid: string;
  sensor: string;
  local: boolean;
  placement?: string;
  visit?: string;
  group: T.Group;
  pending: Map<number, Half>;
  latest: number;
}

const decoder = new TextDecoder();
const limit = 15 * 1024;
/**
 * One surface is about 0.5 MB. They leave when saved photos show the same place, so a room
 * reaches this only when saving falls far behind.
 */
const patches = 150;
/** A newer surface from within this distance and angle shows the same view: keep only it. */
const NEAR = 0.15;
const TURN = Math.cos((6 * Math.PI) / 180 / 2);
/**
 * These surfaces are rough: 80 by 60 depths, a few centimetres off. So they fill in only what
 * nothing else shows, and are drawn this far behind where they are: real surface wins.
 */
const BEHIND = 0.12;
/** They reach this far under what is there already, so that no crack shows between them. */
export const OVERLAP = 0.08;
/** Fewer new triangles than this are not worth a surface. */
const FEW = 60;
/** Rough surface from before the fused one goes after this long at most, ms. */
const BEFORE_MS = 3000;
/** Least time between two checks of what can go, ms. */
const CHECK_MS = 60;

/** Whether saved data already shows this triangle of the place, for what `sensor` saw at `head`. */
export type Shown = (triangle: Triangle, sensor: string, head: number) => boolean;

/** Depth `BEHIND` metres further along each line of sight; the picture stays where it is. */
function sink(material: T.Material) {
  const before = material.onBeforeCompile.bind(material);
  const key = material.customProgramCacheKey.bind(material);
  material.onBeforeCompile = (shader, renderer) => {
    before(shader, renderer);
    shader.vertexShader = shader.vertexShader.replace(
      "#include <project_vertex>",
      `#include <project_vertex>
      vec4 sunk = projectionMatrix * (mvPosition + vec4(normalize(mvPosition.xyz) * ${BEHIND.toFixed(2)}, 0.0));
      gl_Position.z = sunk.z / sunk.w * gl_Position.w;`,
    );
  };
  material.customProgramCacheKey = () => key() + "-sunk";
}

function readStill(data: Uint8Array) {
  const s = JSON.parse(decoder.decode(data)) as Still;
  if (
    !Number.isSafeInteger(s.ms) ||
    !Array.isArray(s.pose) ||
    s.pose.length !== 7 ||
    !s.pose.every(Number.isFinite) ||
    !Array.isArray(s.k) ||
    s.k.length !== 4 ||
    !s.k.every(Number.isFinite) ||
    s.k[0] <= 0 ||
    s.k[1] <= 0 ||
    typeof s.jpeg !== "string" ||
    !s.jpeg.startsWith("/9j/")
  )
    return;
  const norm = Math.hypot(...s.pose.slice(3));
  if (norm < 0.9 || norm > 1.1) return;
  return s;
}

/** Ephemeral Real surfaces. Nothing in this cache enters memory, replay or the API. */
export function roomSurfaces(
  invalidate: () => void,
  cutaway?: Cutaway,
  head: () => number = () => 0,
  /** Gets every look of a scan that has its place, with a picture of its own to keep. */
  onLook?: (look: Look, picture: ImageBitmap) => void,
) {
  const filled = occupancy();
  const keys = new Map<T.Mesh, Keys>();
  let shownNow: Shown | undefined;
  const group = new T.Group();
  const sessions = new Map<string, Session>();
  const drawn = new Map<T.Mesh, () => void>();
  let scans: readonly Scan[] = [];
  let decoding = 0;
  /** Sensors whose surface the server fuses: only their pictures are of use here. */
  const fused = new Set<string>();
  const timers = new Set<ReturnType<typeof setTimeout>>();

  /** Scenes of the place that are not the one on screen. */
  function hide(hidden: ReadonlySet<string>) {
    for (const session of sessions.values()) session.group.visible = !hidden.has(session.sensor);
  }
  function drop(identity: string) {
    const session = sessions.get(identity);
    if (!session) return;
    sessions.delete(identity);
    for (const [mesh, dispose] of drawn) if (mesh.parent === session.group) dispose();
    session.group.removeFromParent();
    invalidate();
  }

  function place(next: readonly Scan[]) {
    scans = next;
    for (const [identity, session] of sessions) {
      const scan = next.find((row) => row.sensorId === session.sensor);
      // Stop ends the stream, not the picture: saved photos are still catching up with it.
      if (scan?.stoppedAt && !session.local && session.visit === scan.id) continue;
      if (!scan || scan.stoppedAt || (session.visit && session.visit !== scan.id)) {
        // Early pairs may beat their first roster. After admission, a missing
        // visit means it was removed or transferred out of this place.
        if (session.visit || scan?.stoppedAt) drop(identity);
        continue;
      }
      session.visit = scan.id;
      if (scan.result === "pending") {
        if (session.placement) drop(identity);
        continue;
      }
      const key = JSON.stringify([scan.id, scan.placement, scan.pose]);
      if (scan.result === "unregistered" || (session.placement && session.placement !== key)) {
        drop(identity);
        continue;
      }
      session.placement = key;
      if (session.local) {
        session.local = false;
        session.pending.clear();
        for (const child of session.group.children) {
          if (!(child instanceof T.Mesh)) continue;
          const material = child.material as T.Material;
          cutaway?.apply(material);
          sink(material);
          material.needsUpdate = true;
        }
        session.group.position.fromArray(scan.pose);
        session.group.quaternion.fromArray(scan.pose, 3).normalize();
        group.add(session.group);
        invalidate();
      }
    }
  }

  async function receive(
    identity: string,
    sid: string,
    topic: string,
    bytes: Uint8Array,
    mark?: Mark,
  ) {
    const local = identity.startsWith("preview:");
    if (!local && !identity.startsWith("sensor:")) return;
    if (
      bytes.length >= limit ||
      (topic !== "depth" && topic !== "surface.v1" && (local || topic !== "still"))
    )
      return;
    const sensor = identity.slice(identity.indexOf(":") + 1);
    const scan = scans.find((row) => row.sensorId === sensor);
    if (
      scan &&
      (scan.stoppedAt || scan.result === "unregistered" || (local && scan.result !== "pending"))
    )
      return;
    try {
      const data = topic === "depth" ? decode(bytes) : readStill(bytes);
      if (
        !data ||
        ("kind" in data && (data.kind !== "depth" || data.width !== 80 || data.height !== 60))
      )
        return;
      let session = sessions.get(identity);
      if (session?.sid !== sid) {
        // The same phone back after a dropped connection goes on with the same surfaces.
        const kept = session && !session.local && !local ? session : undefined;
        if (!kept) drop(identity);
        if (!kept && sessions.size >= 8) drop(sessions.keys().next().value ?? "");
        session = {
          sid,
          sensor,
          local,
          placement: kept?.placement,
          visit: kept?.visit,
          group: kept?.group ?? new T.Group(),
          pending: new Map(),
          latest: -1,
        };
        sessions.set(identity, session);
        if (scan) place(scans);
      }
      const { ms } = data;
      if (ms <= session.latest) return;
      const pending = session.pending;
      const half = pending.get(ms) ?? {};
      if ("kind" in data) half.depth = data.indices;
      else half.still = { ...data, pose: onPath(data.pose, mark) };
      pending.set(ms, half);
      if (pending.size > 48) pending.delete(pending.keys().next().value ?? -1);
      const { depth, still } = half;
      if (!depth || !still || decoding >= 3) return;
      pending.delete(ms);
      session.latest = ms;
      const jpeg = Uint8Array.from(atob(still.jpeg), (c) => c.charCodeAt(0));
      decoding++;
      const bitmap = await createImageBitmap(new Blob([jpeg], { type: "image/jpeg" })).finally(
        () => decoding--,
      );
      if (
        sessions.get(identity) !== session ||
        session.latest !== ms ||
        bitmap.width > 320 ||
        bitmap.height > 320
      ) {
        bitmap.close();
        return;
      }
      const geometry = depthGrid(80, 60, still.k, (i) => depth[i] ?? 0);
      if (!geometry.index?.count) {
        bitmap.close();
        geometry.dispose();
        return;
      }
      const spot = new T.Group();
      spot.position.fromArray(still.pose);
      spot.quaternion.fromArray(still.pose, 3).normalize();
      spot.updateMatrix();
      if (!session.local) {
        session.group.updateMatrix();
        const world = session.group.matrix.clone().multiply(spot.matrix);
        const at = new T.Vector3(),
          turn = new T.Quaternion();
        world.decompose(at, turn, new T.Vector3());
        if (onLook) {
          const look: Look = {
            sensor,
            ms,
            pose: [...at.toArray(), ...turn.toArray()],
            k: still.k,
            depth: { w: 80, h: 60, data: Float32Array.from(depth, (mm) => mm / 1000) },
          };
          // Not awaited: the picture on the surface must not wait for its copy.
          void createImageBitmap(bitmap)
            .then((copy) => {
              onLook(look, copy);
            })
            .catch(() => undefined);
        }
        if (fused.has(sensor)) {
          bitmap.close();
          geometry.dispose();
          return;
        }
        // Only what nothing shows yet. Two rough surfaces of one wall would fight each other.
        const probe = new T.Mesh(geometry);
        probe.applyMatrix4(world);
        const seen = head();
        // First whether it shows anything new at all: a phone held still sends the same view again.
        let fresh = 0;
        trim(probe, (a, b, c) => {
          if (!filled.covers(a, b, c) && !shownNow?.([a, b, c], sensor, seen)) fresh++;
        });
        const left =
          fresh < FEW
            ? 0
            : trim(probe, (a, b, c) => {
                return filled.covers(a, b, c, OVERLAP) || !!shownNow?.([a, b, c], sensor, seen);
              });
        if (left < FEW) {
          bitmap.close();
          geometry.dispose();
          return;
        }
      }
      const map = new T.Texture(bitmap);
      map.flipY = false;
      map.colorSpace = T.SRGBColorSpace;
      map.needsUpdate = true;
      // Per-pixel fallback. Real chunks use offset 1 and stored grids 4.
      const material = new T.MeshBasicMaterial({
        map,
        side: T.DoubleSide,
        polygonOffset: true,
        polygonOffsetFactor: 2,
        polygonOffsetUnits: 2,
      });
      if (!session.local) {
        cutaway?.apply(material);
        sink(material);
      }
      const mesh = new T.Mesh(geometry, material);
      mesh.position.fromArray(still.pose);
      mesh.quaternion.fromArray(still.pose, 3).normalize();
      mesh.userData.pick = true;
      mesh.userData.ms = ms;
      mesh.userData.sensor = sensor;
      mesh.userData.head = head();
      for (const [older, dispose] of session.local ? drawn : [])
        if (
          older.parent === session.group &&
          older.position.distanceTo(mesh.position) < NEAR &&
          Math.abs(older.quaternion.dot(mesh.quaternion)) > TURN
        )
          dispose();
      session.group.add(mesh);
      if (!session.local && !session.group.parent) group.add(session.group);
      drawn.set(mesh, () => {
        drawn.delete(mesh);
        mesh.removeFromParent();
        filled.remove(keys.get(mesh));
        keys.delete(mesh);
        geometry.dispose();
        bitmap.close();
        map.dispose();
        material.dispose();
      });
      if (!session.local) keys.set(mesh, filled.add(mesh));
      if (drawn.size > patches) {
        // The one with the least left of it: the rest of its view is shown by now.
        const size = (m: T.Mesh) => (m.userData.left as number | undefined) ?? Infinity;
        let least = drawn.keys().next().value;
        for (const other of drawn.keys())
          if (least && other !== mesh && size(other) < size(least)) least = other;
        if (least) drawn.get(least)?.();
      }
      invalidate();
    } catch {
      // Bad depth, JSON or JPEG affects only this preview.
    }
  }
  let checked = 0;
  /**
   * Take out the triangles that saved data now shows. One surface per call, in turn, and only
   * after `revision` says that something new is shown.
   */
  function settle(shown: Shown, revision = NaN) {
    shownNow = shown;
    const now = performance.now();
    if (now - checked < CHECK_MS && !Number.isNaN(revision)) return;
    for (const [mesh, dispose] of drawn) {
      if (mesh.parent?.parent !== group || mesh.userData.revision === revision) continue;
      checked = now;
      mesh.userData.revision = revision;
      // Last in turn next time.
      drawn.delete(mesh);
      drawn.set(mesh, dispose);
      let cut = false;
      const { sensor, head: since } = mesh.userData as { sensor: string; head: number };
      const left = trim(mesh, (a, b, c) => {
        const gone = shown([a, b, c], sensor, since);
        cut ||= gone;
        return gone;
      });
      mesh.userData.left = left;
      if (!left) dispose();
      if (cut) invalidate();
      return;
    }
  }
  function holding() {
    for (const session of sessions.values())
      if (session.local && session.group.children.length) return session.group;
    return undefined;
  }
  return {
    group,
    hide,
    receive,
    place,
    settle,
    holding,
    /** Whether the server fuses this sensor's surface now. */
    fuse(sensor: string, on: boolean) {
      if (!on) fused.delete(sensor);
      if (!on || fused.has(sensor)) return;
      fused.add(sensor);
      const timer = setTimeout(() => {
        timers.delete(timer);
        if (!fused.has(sensor)) return;
        for (const [mesh, dispose] of drawn)
          if (mesh.userData.sensor === sensor && mesh.parent?.parent === group) dispose();
        invalidate();
      }, BEFORE_MS);
      timers.add(timer);
    },
    disconnected(identity: string, sid: string) {
      const session = sessions.get(identity);
      if (session?.sid === sid && session.local) drop(identity);
    },
    leave(sensor: string) {
      // What it showed in the place stays until saved photos take over.
      drop("preview:" + sensor);
    },
    reset() {
      timers.forEach(clearTimeout);
      timers.clear();
      fused.clear();
      for (const identity of sessions.keys()) drop(identity);
    },
  };
}
