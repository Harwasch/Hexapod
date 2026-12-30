import { useEffect } from "react";
import { BufferGeometry, Group, LineBasicMaterial, LineSegments, Quaternion, Vector3 } from "three";
import type { join } from "./room";
import { appeared, type Element, type Snapshot } from "./store";
import type { Factory } from "./layers/layer";

type Scan = NonNullable<Snapshot["scans"]>[number];
type Phase = "Uploading" | "Aligning" | "Building";

/** Only poses recorded by this scan. Never join two visits from the same phone. */
export function recorded(scan: Scan | undefined, elements: Element[]) {
  if (!scan?.sensorId || !scan.stoppedAt) return [];
  const start = Date.parse(scan.startedAt),
    end = Date.parse(scan.stoppedAt);
  const prefix = "kf:" + scan.sensorId + ":";
  return elements
    .filter(
      (e) =>
        e.layer === "photo" &&
        e.class === "keyframe" &&
        !e.supersededAt &&
        (e.id.startsWith("kf:") ? e.id.startsWith(prefix) : e.evidenceRefs[0] === scan.sensorId) &&
        appeared(e) >= start &&
        appeared(e) <= end &&
        e.pose.length === 7 &&
        e.pose.every(Number.isFinite),
    )
    .sort((a, b) => appeared(a) - appeared(b) || a.version - b.version);
}

/** A build confirms the upload, not how many frames its current stage has processed. */
export function segments(photos: Pick<Element, "pose">[], phase: Phase, fraction: number | null) {
  const paths: Vector3[] = [],
    frames: Vector3[] = [];
  const count = Math.floor(photos.length * (fraction ?? 0));
  const end = phase === "Uploading" ? count : photos.length;
  const edges = Math.min(256, end - 1);
  for (let i = 1; i <= edges; i++) {
    const from = photos[Math.floor(((i - 1) * (end - 1)) / edges)];
    const to = photos[Math.floor((i * (end - 1)) / edges)];
    if (from && to)
      paths.push(new Vector3().fromArray(from.pose), new Vector3().fromArray(to.pose));
  }
  const slots = Math.min(32, photos.length);
  const lit = Math.floor(slots * (fraction ?? 0));
  for (let i = 1; i <= lit; i++) {
    const index = Math.ceil((i * photos.length) / slots) - 1;
    const photo = photos[index];
    if (!photo) continue;
    const point = new Vector3().fromArray(photo.pose);
    const rotation = new Quaternion().fromArray(photo.pose, 3).normalize();
    const corner = (x: number, y: number) =>
      new Vector3(x * 0.065, y * 0.043, 0).applyQuaternion(rotation).add(point);
    const a = corner(-1, -1),
      b = corner(-1, 1),
      c = corner(1, 1),
      d = corner(1, -1);
    frames.push(a, b, b, c, c, d, d, a);
  }
  return { paths, frames };
}

function trace(
  scan: string | null | undefined,
  phase: Phase,
  fraction: number | null,
  poses?: number[][],
): Factory {
  return ({ state, renderer, invalidate }) => {
    const group = new Group();
    const ink = getComputedStyle(renderer.domElement).getPropertyValue("--ink").trim();
    const line = (opacity: number) => {
      const material = new LineBasicMaterial({
        color: ink,
        depthTest: false,
        depthWrite: false,
        transparent: true,
        opacity,
      });
      const stroke = new LineSegments(new BufferGeometry(), material);
      stroke.renderOrder = 7;
      group.add(stroke);
      return stroke;
    };
    const path = line(0.64),
      lights = line(1);
    const update = () => {
      const { elements, scans } = state.store.getState();
      const { paths, frames } = segments(
        poses
          ? poses.map((pose) => ({ pose }))
          : recorded(
              scans.find((s) => s.id === scan),
              elements,
            ),
        phase,
        fraction,
      );
      for (const [stroke, points] of [
        [path, paths],
        [lights, frames],
      ] as const) {
        stroke.geometry.dispose();
        stroke.visible = points.length > 0;
        stroke.geometry = new BufferGeometry().setFromPoints(points);
      }
      invalidate();
    };
    update();
    const unsubscribe = state.store.subscribe((next, last) => {
      if (next.elements !== last.elements || next.scans !== last.scans) update();
    });
    return {
      group,
      dispose() {
        unsubscribe();
        for (const stroke of [path, lights]) {
          stroke.geometry.dispose();
          stroke.material.dispose();
        }
      },
    };
  };
}

export function useScanTrace(
  session: ReturnType<typeof join> | null,
  scan: string | null | undefined,
  phase: Phase | null,
  fraction: number | null,
  poses?: number[][],
) {
  useEffect(() => {
    if (!session || (!scan && !poses?.length) || !phase || (phase === "Uploading" && !fraction))
      return;
    return session.view.attach(trace(scan, phase, fraction, poses)).remove;
  }, [session, scan, phase, fraction, poses]);
}
