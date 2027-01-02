import { Box3, Group, Vector3 } from "three";
import type { join } from "../room";

/** Fit points into the unobstructed rectangle. For every side of the frustum
 * find its innermost possible plane, then back up until opposite sides meet.
 * Keeping the orbit axis near -Z leaves the long wall legible in portrait. */
export function overview(points: Vector3[], width: number, height: number, compact: boolean) {
  if (!points.length || width < 1 || height < 1) return;
  const portrait = width < height;
  const top = Math.min(height * 0.21, compact ? 120 : 72);
  const bounds = new Box3().setFromPoints(points);
  const centre = bounds.getCenter(new Vector3());
  const tilt = Math.max(0.64, Math.min(1.1, bounds.getSize(new Vector3()).length() / 65));
  const yaw = portrait ? 0.09 : 0.24;
  const back = new Vector3(
    Math.sin(yaw) * Math.cos(tilt),
    Math.sin(tilt),
    Math.cos(yaw) * Math.cos(tilt),
  );
  const right = new Vector3(Math.cos(yaw), 0, -Math.sin(yaw));
  const up = back.clone().cross(right);
  const tangent = Math.tan((22 * Math.PI) / 180);
  const x = ((tangent * width) / height) * (portrait ? 0.91 : 0.86);
  const y = tangent * (1 - (2 * top) / height);
  let left = -Infinity,
    rightmost = -Infinity,
    above = -Infinity,
    below = -Infinity;
  for (const point of points) {
    const p = point.clone().sub(centre);
    const depth = p.dot(back);
    left = Math.max(left, -p.dot(right) + depth * x);
    rightmost = Math.max(rightmost, p.dot(right) + depth * x);
    above = Math.max(above, p.dot(up) + depth * y);
    below = Math.max(below, -p.dot(up) + depth * y);
  }
  const distance = Math.max(1, (left + rightmost) / (2 * x), (above + below) / (2 * y));
  const target = centre
    .addScaledVector(right, (rightmost - left) / 2)
    .addScaledVector(up, (above - below) / 2);
  return {
    eye: target.clone().addScaledVector(back, distance),
    target,
    far: Math.max(150, distance * 4),
  };
}

type View = NonNullable<ReturnType<typeof overview>>;
export interface Card {
  left: number;
  right: number;
  top: number;
}

/** A question lies on top of the room, which keeps its size. Only if the card covers the area it
 * asks about does the view slide, and no further than that takes. */
export function slide(
  view: View,
  area: Vector3[],
  width: number,
  height: number,
  card: Card,
  compact: boolean,
): View {
  const back = view.eye.clone().sub(view.target).normalize();
  const right = new Vector3(0, 1, 0).cross(back).normalize();
  const up = back.clone().cross(right);
  const unit = (2 * Math.tan((22 * Math.PI) / 180)) / height;
  const pixels = area.map((point) => {
    const p = point.clone().sub(view.eye);
    const scale = Math.max(0.1, -p.dot(back)) * unit;
    return { x: width / 2 + p.dot(right) / scale, y: height / 2 - p.dot(up) / scale, scale };
  });
  if (!pixels.length) return view;
  const margin = 16;
  const xs = pixels.map((p) => p.x);
  const ys = pixels.map((p) => p.y);
  // To the side first, then up. An area larger than the space keeps its far edge in view.
  const dx =
    Math.min(...xs) < margin
      ? margin - Math.min(...xs)
      : Math.min(0, Math.max(margin - Math.min(...xs), width - margin - Math.max(...xs)));
  const beside =
    Math.max(...xs) + dx < card.left - margin || Math.min(...xs) + dx > card.right + margin;
  const floor = (beside ? height : card.top) - margin;
  const ceiling = Math.min(height * 0.21, compact ? 120 : 72);
  const dy =
    Math.max(...ys) > floor
      ? Math.max(floor - Math.max(...ys), Math.min(0, ceiling - Math.min(...ys)))
      : Math.max(0, ceiling - Math.min(...ys));
  if (Math.abs(dx) < 1 && Math.abs(dy) < 1) return view;
  // The nearest corner moves furthest on the screen, so the farthest decides.
  const scale = Math.max(...pixels.map((p) => p.scale));
  const move = right.multiplyScalar(-dx * scale).addScaledVector(up, dy * scale);
  return { ...view, eye: view.eye.clone().add(move), target: view.target.clone().add(move) };
}

/** The same direction, close to the drone. It stays above the middle, so a card never covers it. */
export function near(room: View, drone: Vector3, compact: boolean): View {
  const away = room.eye.clone().sub(room.target);
  const distance = Math.max(2.2, Math.min(9, away.length() / 2));
  const back = away.normalize();
  const up = back.clone().cross(new Vector3(0, 1, 0).cross(back).normalize());
  const below = (compact ? 0.18 : 0.1) * distance * Math.tan((22 * Math.PI) / 180);
  const target = drone.clone().addScaledVector(up, -below);
  return { eye: target.clone().addScaledVector(back, distance), target, far: room.far };
}

type Session = ReturnType<typeof join>;
/** What the view does by itself. `free` once a person has moved it. */
export type Mode = "room" | "follow" | "free";

export function framing(
  host: HTMLElement,
  session: Session,
  drone: () => Vector3 | undefined = () => undefined,
) {
  let mode: Mode = "room";
  const listeners = new Set<() => void>();
  let mission: Vector3[] = [];
  let asked: Vector3[] | undefined;
  let held: View | undefined;
  let shown: Vector3 | undefined;
  let aimed = new Vector3();
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const small = matchMedia("(max-width: 1000px)");
  let ticked = 0;
  const attachment = session.view.attach(({ camera }) => ({
    camera,
    group: new Group(),
    frame(head: number) {
      const at = mode === "follow" && head === Infinity && held ? drone() : undefined;
      if (!at || !held) return;
      const now = performance.now();
      const ease = reduced.matches ? 1 : 1 - Math.exp(-Math.min(100, now - ticked) / 300);
      ticked = now;
      const next = near(held, at, small.matches);
      if (shown && shown.distanceTo(next.eye) < 0.002) return;
      // The eye and the target ease together, so the room glides and never turns.
      const target = shown ? aimed.clone().lerp(next.target, ease) : next.target;
      const eye = shown ? shown.clone().lerp(next.eye, ease) : next.eye;
      look(eye, target);
    },
  }));
  const { camera } = attachment.layer;
  const normal = camera.far;
  const limit = session.view.orbitLimits.maxDistance;
  function look(eye: Vector3, target: Vector3) {
    shown = eye;
    aimed = target;
    session.view.look(eye.toArray(), target.toArray(), true);
  }
  function change(next: Mode) {
    if (mode === next) return;
    mode = next;
    listeners.forEach((listener) => listener());
  }
  function fit() {
    if (
      mode === "free" ||
      session.state.store.getState().review ||
      host.closest('.room:is([data-panel="camera"],[data-panel="draw"],[data-sim="true"])')
    )
      return;
    const points = [...mission];
    // The map lies on the floor. Include the measured walls and shelves too,
    // so an overhead boundary cannot push their tops behind the preview.
    const seen = session.state.store
      .getState()
      .elements.filter(
        (e) =>
          e.drone &&
          !e.supersededAt &&
          e.class === "keyframe" &&
          e.bounds?.length === 6 &&
          e.bounds.every(Number.isFinite),
      )
      .map((e) => e.bounds);
    // One stray distance in one picture must not shrink the room. A second picture confirms it.
    const spare = seen.length > 3 ? 1 : 0;
    const edge = (i: number) => {
      const row = seen.map((b) => b[i] ?? 0).sort((p, q) => (i < 3 ? p - q : q - p));
      return row[spare] ?? 0;
    };
    const box = new Box3();
    if (seen.length)
      box.set(new Vector3(edge(0), edge(1), edge(2)), new Vector3(edge(3), edge(4), edge(5)));
    if (!box.isEmpty()) {
      // Nothing stands at the near top edge of a room seen from above: leave that air out.
      const middle = (box.min.y + box.max.y) / 2;
      for (const x of [box.min.x, box.max.x])
        points.push(
          new Vector3(x, box.min.y, box.min.z),
          new Vector3(x, box.max.y, box.min.z),
          new Vector3(x, box.min.y, box.max.z),
          new Vector3(x, middle, box.max.z),
        );
    }
    if (!points.length) {
      delete host.dataset.droneFit;
      return;
    }
    const compact = small.matches;
    host.dataset.droneFit = "true";
    const width = host.clientWidth;
    const height = host.clientHeight;
    const next = overview(points, width, height, compact);
    if (!next) return;
    // A new picture a second must not keep the view creeping. Under a question it stays as it is.
    const apart = held ? next.eye.distanceTo(held.eye) / next.eye.distanceTo(next.target) : 1;
    if (!held || (!asked && apart >= 0.06)) held = next;
    camera.far = held.far;
    session.view.orbitLimits.maxDistance = Math.max(limit, held.far / 3);
    camera.updateProjectionMatrix();
    if (mode === "follow") {
      // Every frame moves it from here on.
      if (!shown) look(held.eye, held.target);
      return;
    }
    let view = held;
    const rect = asked && host.querySelector(".mission-question")?.getBoundingClientRect();
    if (asked && rect) {
      const frame = host.getBoundingClientRect();
      // Room for the whole card, including the measurements that open in it.
      const reserve = Math.min(height * 0.46, compact ? 299 : 268);
      const card = {
        left: rect.left - frame.left,
        right: rect.right - frame.left,
        top: Math.min(rect.top - frame.top, height - reserve),
      };
      view = slide(held, asked, width, height, card, compact);
    }
    if (shown && shown.distanceTo(view.eye) < 1e-3) return;
    look(view.eye, view.target);
  }
  // Keep the live view itself. Other scene tools update its methods in place.
  const resetStage = session.view.reset.bind(session.view);
  function reset() {
    change("room");
    held = shown = undefined;
    fit();
  }
  session.view.reset = () => {
    resetStage();
    reset();
  };
  const observer = new ResizeObserver(() => {
    held = shown = undefined;
    fit();
  });
  observer.observe(host);
  const stop = (event: Event) => {
    if (event.target !== host.querySelector("canvas")) return;
    change("free");
  };
  const events = ["pointerdown", "wheel", "keydown"];
  for (const event of events) host.addEventListener(event, stop, { passive: true });
  const unsubscribe = session.state.store.subscribe((next, prev) => {
    if (next.elements !== prev.elements) fit();
  });
  return {
    set(points: Vector3[], question?: Vector3[]) {
      mission = points;
      asked = question;
      fit();
    },
    reset: () => {
      reset();
    },
    mode: () => mode,
    watch: (listener: () => void) => {
      listeners.add(listener);
      return () => void listeners.delete(listener);
    },
    follow: () => {
      change("follow");
      fit();
    },
    dispose() {
      session.view.reset = resetStage;
      observer.disconnect();
      unsubscribe();
      for (const event of events) host.removeEventListener(event, stop);
      delete host.dataset.droneFit;
      camera.far = normal;
      session.view.orbitLimits.maxDistance = limit;
      camera.updateProjectionMatrix();
      attachment.remove();
    },
  };
}
