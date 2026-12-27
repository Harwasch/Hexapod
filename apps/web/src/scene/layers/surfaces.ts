import * as T from "three";
import { decode } from "@twin/live";
import type { Cutaway } from "../cutaway";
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
/** Points checked per surface, and the share saved photos must show before it goes. */
const PROBES = 40;
const SHOWN = 0.9;

/** Whether saved data already shows this point of the place, for what `sensor` saw at `head`. */
export type Shown = (point: T.Vector3, sensor: string, head: number) => boolean;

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
) {
  const group = new T.Group();
  const sessions = new Map<string, Session>();
  const drawn = new Map<T.Mesh, () => void>();
  let scans: readonly Scan[] = [];
  let decoding = 0;
  const point = new T.Vector3();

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
          if (child instanceof T.Mesh) cutaway?.apply(child.material as T.Material);
        }
        session.group.position.fromArray(scan.pose);
        session.group.quaternion.fromArray(scan.pose, 3).normalize();
        group.add(session.group);
        invalidate();
      }
    }
  }

  async function receive(identity: string, sid: string, topic: string, bytes: Uint8Array) {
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
      else half.still = data;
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
      if (!session.local) cutaway?.apply(material);
      const mesh = new T.Mesh(geometry, material);
      mesh.position.fromArray(still.pose);
      mesh.quaternion.fromArray(still.pose, 3).normalize();
      mesh.userData.pick = true;
      mesh.userData.ms = ms;
      mesh.userData.sensor = sensor;
      mesh.userData.head = head();
      for (const [older, dispose] of drawn)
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
        geometry.dispose();
        bitmap.close();
        map.dispose();
        material.dispose();
      });
      if (drawn.size > patches) drawn.values().next().value?.();
      invalidate();
    } catch {
      // Bad depth, JSON or JPEG affects only this preview.
    }
  }
  /**
   * Let go of surfaces that saved photos or the finished model now show. One per call, in
   * turn, so it costs the same however many are held.
   */
  function settle(shown: Shown) {
    const next = drawn.entries().next().value;
    if (!next) return;
    const [mesh, dispose] = next;
    drawn.delete(mesh);
    drawn.set(mesh, dispose);
    if (mesh.parent?.parent !== group) return;
    mesh.updateWorldMatrix(true, false);
    const position = mesh.geometry.getAttribute("position");
    const index = mesh.geometry.index;
    if (!index) return;
    const step = Math.max(1, Math.floor(index.count / PROBES));
    let seen = 0,
      count = 0;
    for (let i = 0; i < index.count; i += step, count++) {
      point.fromBufferAttribute(position, index.getX(i)).applyMatrix4(mesh.matrixWorld);
      if (shown(point, mesh.userData.sensor as string, mesh.userData.head as number)) seen++;
    }
    if (seen >= SHOWN * count) {
      dispose();
      invalidate();
    }
  }
  function holding() {
    for (const session of sessions.values())
      if (session.local && session.group.children.length) return session.group;
    return undefined;
  }
  return {
    group,
    receive,
    place,
    settle,
    holding,
    disconnected(identity: string, sid: string) {
      const session = sessions.get(identity);
      if (session?.sid === sid && session.local) drop(identity);
    },
    leave(sensor: string) {
      // What it showed in the place stays until saved photos take over.
      drop("preview:" + sensor);
    },
    reset() {
      for (const identity of sessions.keys()) drop(identity);
    },
  };
}
