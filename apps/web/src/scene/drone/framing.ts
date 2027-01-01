import { Box3, Group, Vector3 } from "three";
import type { join } from "../room";

/** Fit points into the unobstructed rectangle. For every side of the frustum
 * find its innermost possible plane, then back up until opposite sides meet.
 * Keeping the orbit axis near -Z leaves the long wall legible in portrait. */
export function overview(
  points: Vector3[],
  width: number,
  height: number,
  question: boolean,
  compact: boolean,
) {
  if (!points.length || width < 1 || height < 1) return;
  const portrait = width < height;
  const top = Math.min(height * 0.21, compact ? 120 : 72);
  // Reserve the full card, including the outline and the quiet action,
  // so opening the measurements never moves the area under the buttons.
  const bottom = question ? Math.min(height * 0.46, compact ? 299 : 268) : top;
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
  const z = tangent * (1 - (2 * bottom) / height);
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
    below = Math.max(below, -p.dot(up) + depth * z);
  }
  const distance = Math.max(1, (left + rightmost) / (2 * x), (above + below) / (y + z));
  const target = centre
    .addScaledVector(right, (rightmost - left) / 2)
    .addScaledVector(up, (above - below + (z - y) * distance) / 2);
  return {
    eye: target.clone().addScaledVector(back, distance),
    target,
    far: Math.max(150, distance * 4),
  };
}

type Session = ReturnType<typeof join>;

export function framing(host: HTMLElement, session: Session) {
  let manual = false;
  let mission: Vector3[] = [];
  let question = false;
  let held: Vector3 | undefined;
  const attachment = session.view.attach(({ camera }) => ({ camera, group: new Group() }));
  const { camera } = attachment.layer;
  const normal = camera.far;
  const limit = session.view.orbitLimits.maxDistance;
  function fit() {
    if (
      manual ||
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
    const compact = matchMedia("(max-width: 1000px)").matches;
    host.dataset.droneFit = "true";
    const view = overview(points, host.clientWidth, host.clientHeight, question, compact);
    if (!view) return;
    // A new picture a second must not keep the view creeping.
    if (held && view.eye.distanceTo(held) < 0.06 * view.eye.distanceTo(view.target)) return;
    held = view.eye;
    camera.far = view.far;
    session.view.orbitLimits.maxDistance = Math.max(limit, view.far / 3);
    camera.updateProjectionMatrix();
    session.view.look(view.eye.toArray(), view.target.toArray(), true);
  }
  // Keep the live view itself. Other scene tools update its methods in place.
  const resetStage = session.view.reset.bind(session.view);
  function reset() {
    manual = false;
    held = undefined;
    fit();
  }
  session.view.reset = () => {
    resetStage();
    reset();
  };
  const observer = new ResizeObserver(() => {
    held = undefined;
    fit();
  });
  observer.observe(host);
  const stop = (event: Event) => {
    if (event.target !== host.querySelector("canvas")) return;
    manual = true;
  };
  const events = ["pointerdown", "wheel", "keydown"];
  for (const event of events) host.addEventListener(event, stop, { passive: true });
  const unsubscribe = session.state.store.subscribe((next, prev) => {
    if (next.elements !== prev.elements) fit();
  });
  return {
    set(points: Vector3[], asking: boolean) {
      if (question !== asking || mission.length !== points.length) held = undefined;
      mission = points;
      question = asking;
      fit();
    },
    reset,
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
