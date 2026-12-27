import * as T from "three";

/** World point under a viewport position (-1..1), or null for empty sky. */
export type Pick = (ndc: T.Vector2) => T.Vector3 | null;

const UP = new T.Vector3(0, 1, 0);
/** Never look closer than this to straight up or down (radians). */
const POLE = 0.04;
/** One frame at 60 Hz, the rate the damping constant was tuned at (ms). */
const FRAME_MS = 1000 / 60;
/** A drag that paused this long before release does not coast (ms). */
const RELEASE_MS = 80;
/** Coasting stops below these speeds: 1e-4 rad and 1e-4 m per 60 Hz frame, per ms. */
const STILL = 1e-4 / FRAME_MS;
const PAN_STILL = (1e-4 / FRAME_MS) ** 2;

/**
 * Turn the camera rig around a world pivot. Yaw turns about the vertical
 * through the pivot; pitch about the camera's horizontal axis through it.
 * Position and target move rigidly, so the pivot stays where it is on screen.
 */
export function rotateAbout(
  position: T.Vector3,
  target: T.Vector3,
  pivot: T.Vector3,
  yaw: number,
  pitch: number,
) {
  const forward = target.clone().sub(position).normalize();
  const angle = forward.angleTo(UP);
  // Keep the view between the poles. Pitching up (positive) lowers the angle.
  const limited = T.MathUtils.clamp(angle - pitch, POLE, Math.PI - POLE);
  const tilt = angle - limited;
  const right = forward.clone().cross(UP).normalize();
  const turn = new T.Quaternion()
    .setFromAxisAngle(UP, yaw)
    .multiply(new T.Quaternion().setFromAxisAngle(right, tilt));
  for (const point of [position, target]) point.sub(pivot).applyQuaternion(turn).add(pivot);
}

/** Scale the rig toward a world point; factor < 1 zooms in. Direction is unchanged. */
export function zoomAbout(
  position: T.Vector3,
  target: T.Vector3,
  point: T.Vector3,
  factor: number,
  min: number,
  max: number,
) {
  const reach = position.distanceTo(point);
  const span = position.distanceTo(target);
  let f = factor;
  if (reach * f < min) f = Math.min(1, min / Math.max(reach, 1e-6));
  if (span * f > max) f = Math.max(1, max / Math.max(span, 1e-6));
  for (const p of [position, target]) p.sub(point).multiplyScalar(f).add(point);
  return f;
}

/** Slide the rig in the view plane by a world offset. */
export function panBy(position: T.Vector3, target: T.Vector3, offset: T.Vector3) {
  position.add(offset);
  target.add(offset);
}

interface Pointer {
  x: number;
  y: number;
}

/**
 * Map-style orbit: drag turns about the point under the cursor, right or
 * modified drag pans with that point held under the cursor, the wheel zooms
 * toward the cursor, and every motion coasts to a stop. Touch: one finger
 * orbits, two fingers pan and pinch.
 */
export function orbit(
  camera: T.PerspectiveCamera,
  element: HTMLElement,
  pick: Pick,
  change: () => void,
) {
  const target = new T.Vector3();
  const saved = { position: new T.Vector3(), target: new T.Vector3() };
  const state = {
    minDistance: 0.3,
    maxDistance: 55,
    damping: 0.86,
  };
  const pointers = new Map<number, Pointer>();
  let mode: "orbit" | "pan" | null = null;
  let pivot = new T.Vector3();
  let depth = 1;
  let pinch = 0;
  // Coasting velocities after release, per millisecond, so a coast covers the same angle
  // at 60 Hz, 120 Hz or on a slow phone. `zoom` is the log-scale step still to apply.
  const coast = { yaw: 0, pitch: 0, pan: new T.Vector3(), zoom: 0 };
  const zoomPoint = new T.Vector3();
  let frame = 0;
  /** When the last tick ran (rAF time), and when the drag last moved (event time). */
  let ticked = 0;
  let moved = 0;

  function aim() {
    camera.lookAt(target);
    camera.updateMatrixWorld();
  }
  function ndc(x: number, y: number) {
    const rect = element.getBoundingClientRect();
    return new T.Vector2(
      (2 * (x - rect.left)) / Math.max(1, rect.width) - 1,
      1 - (2 * (y - rect.top)) / Math.max(1, rect.height),
    );
  }
  /** The picked point, or the point at the target's depth along the ray. */
  function under(x: number, y: number) {
    const at = ndc(x, y);
    const hit = pick(at);
    if (hit) return hit;
    const ray = new T.Raycaster();
    ray.setFromCamera(at, camera);
    return ray.ray.at(camera.position.distanceTo(target), new T.Vector3());
  }
  function rotate(dx: number, dy: number) {
    const height = Math.max(1, element.clientHeight);
    const yaw = (-2 * Math.PI * dx) / height;
    // Dragging down looks further down, as on a map.
    const pitch = (-Math.PI * dy) / height;
    rotateAbout(camera.position, target, pivot, yaw, pitch);
    return { yaw, pitch };
  }
  function slide(dx: number, dy: number) {
    const height = Math.max(1, element.clientHeight);
    const scale = (2 * depth * Math.tan(T.MathUtils.degToRad(camera.fov / 2))) / height;
    const right = new T.Vector3().setFromMatrixColumn(camera.matrixWorld, 0);
    const up = new T.Vector3().setFromMatrixColumn(camera.matrixWorld, 1);
    const offset = right.multiplyScalar(-dx * scale).add(up.multiplyScalar(dy * scale));
    panBy(camera.position, target, offset);
    return offset;
  }
  function zoom(factor: number, point: T.Vector3) {
    zoomAbout(camera.position, target, point, factor, state.minDistance, state.maxDistance);
  }
  function centre() {
    const list = Array.from(pointers.values());
    const x = list.reduce((sum, p) => sum + p.x, 0) / list.length;
    const y = list.reduce((sum, p) => sum + p.y, 0) / list.length;
    return { x, y };
  }
  function spread() {
    const [a, b] = Array.from(pointers.values());
    return a && b ? Math.hypot(a.x - b.x, a.y - b.y) : 0;
  }
  function begin(x: number, y: number, next: "orbit" | "pan") {
    mode = next;
    pivot = under(x, y);
    const forward = new T.Vector3();
    camera.getWorldDirection(forward);
    depth = Math.max(0.05, pivot.clone().sub(camera.position).dot(forward));
    coast.yaw = coast.pitch = coast.zoom = 0;
    coast.pan.set(0, 0, 0);
    moved = 0;
  }
  /** Fold one drag step into the release velocity, smoothing uneven event spacing. */
  function track(time: number, yaw: number, pitch: number, pan?: T.Vector3) {
    const dt = moved ? T.MathUtils.clamp(time - moved, 1, 100) : FRAME_MS;
    // A move that went nowhere means the hand stopped: no carry-over from before it.
    const still = !yaw && !pitch && !pan?.lengthSq();
    const keep = moved && !still ? 0.4 : 0;
    moved = time;
    coast.yaw = keep * coast.yaw + ((1 - keep) * yaw) / dt;
    coast.pitch = keep * coast.pitch + ((1 - keep) * pitch) / dt;
    if (pan) coast.pan.multiplyScalar(keep).addScaledVector(pan, (1 - keep) / dt);
  }
  function tick(time: number) {
    frame = 0;
    // A long gap (a background tab, the first frame) counts as one frame.
    const dt = ticked && time > ticked ? Math.min(time - ticked, 4 * FRAME_MS) : FRAME_MS;
    ticked = time;
    const decay = state.damping ** (dt / FRAME_MS);
    // How far the decaying speed carries in dt: exactly one frame's worth at 60 Hz, as tuned,
    // and the same total distance at any frame rate.
    const reach = ((1 - decay) * FRAME_MS) / (1 - state.damping);
    let moving = false;
    if (!mode && (Math.abs(coast.yaw) > STILL || Math.abs(coast.pitch) > STILL)) {
      rotateAbout(camera.position, target, pivot, coast.yaw * reach, coast.pitch * reach);
      coast.yaw *= decay;
      coast.pitch *= decay;
      moving = true;
    }
    if (!mode && coast.pan.lengthSq() > PAN_STILL) {
      panBy(camera.position, target, coast.pan.clone().multiplyScalar(reach));
      coast.pan.multiplyScalar(decay);
      moving = true;
    }
    if (Math.abs(coast.zoom) > 1e-4) {
      // Wheel zoom eases in: apply 30 % of the remaining step per 60 Hz frame.
      const step = coast.zoom * (1 - 0.7 ** (dt / FRAME_MS));
      zoom(Math.exp(step), zoomPoint);
      coast.zoom -= step;
      moving = true;
    }
    aim();
    change();
    if (moving) frame = requestAnimationFrame(tick);
    else ticked = 0;
  }
  function wake() {
    if (!frame) frame = requestAnimationFrame(tick);
  }

  function down(event: PointerEvent) {
    if (element.dataset.placing) return;
    element.focus({ preventScroll: true });
    element.setPointerCapture?.(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    if (pointers.size === 1) {
      const pan =
        event.pointerType === "mouse" &&
        (event.button !== 0 || event.shiftKey || event.ctrlKey || event.metaKey);
      begin(event.clientX, event.clientY, pan ? "pan" : "orbit");
    } else if (pointers.size === 2) {
      const c = centre();
      begin(c.x, c.y, "pan");
      pinch = spread();
    }
  }
  function move(event: PointerEvent) {
    const previous = pointers.get(event.pointerId);
    if (!previous || !mode) return;
    if (pointers.size === 1) {
      const dx = event.clientX - previous.x,
        dy = event.clientY - previous.y;
      previous.x = event.clientX;
      previous.y = event.clientY;
      if (mode === "orbit") {
        const { yaw, pitch } = rotate(dx, dy);
        track(event.timeStamp, yaw, pitch);
      } else track(event.timeStamp, 0, 0, slide(dx, dy));
    } else {
      const before = centre();
      const gap = pinch;
      previous.x = event.clientX;
      previous.y = event.clientY;
      const after = centre();
      const offset = slide(after.x - before.x, after.y - before.y);
      track(event.timeStamp, 0, 0, offset);
      pinch = spread();
      if (gap > 0 && pinch > 0) {
        pivot.add(offset);
        zoom(gap / pinch, pivot);
      }
    }
    aim();
    change();
  }
  function up(event: PointerEvent) {
    if (!pointers.delete(event.pointerId)) return;
    element.releasePointerCapture?.(event.pointerId);
    if (pointers.size === 1) {
      // One finger left: continue orbiting from it without a jump.
      const rest = pointers.values().next().value;
      if (rest) begin(rest.x, rest.y, "orbit");
      return;
    }
    if (pointers.size) return;
    mode = null;
    // Held still before letting go: stop where it is, no drift.
    if (!moved || event.timeStamp - moved > RELEASE_MS) {
      coast.yaw = coast.pitch = 0;
      coast.pan.set(0, 0, 0);
    }
    wake();
  }
  function wheel(event: WheelEvent) {
    event.preventDefault();
    const lines = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1;
    const amount = T.MathUtils.clamp(event.deltaY * lines, -400, 400);
    zoomPoint.copy(under(event.clientX, event.clientY));
    coast.zoom += amount * 0.0022;
    wake();
  }
  function menu(event: Event) {
    event.preventDefault();
  }
  element.style.touchAction = "none";
  element.addEventListener("pointerdown", down);
  element.addEventListener("pointermove", move);
  element.addEventListener("pointerup", up);
  element.addEventListener("pointercancel", up);
  element.addEventListener("wheel", wheel, { passive: false });
  element.addEventListener("contextmenu", menu);

  return {
    target,
    state,
    /** Apply a keyboard turn about the target. */
    turn(yaw: number, pitch: number) {
      rotateAbout(camera.position, target, target.clone(), yaw, pitch);
      aim();
      change();
    },
    zoom(factor: number) {
      zoom(factor, target.clone());
      aim();
      change();
    },
    /** Re-aim after moving the camera or target directly. */
    update() {
      aim();
    },
    saveState() {
      saved.position.copy(camera.position);
      saved.target.copy(target);
    },
    reset() {
      coast.yaw = coast.pitch = coast.zoom = 0;
      coast.pan.set(0, 0, 0);
      camera.position.copy(saved.position);
      target.copy(saved.target);
      aim();
      change();
    },
    dispose() {
      cancelAnimationFrame(frame);
      element.removeEventListener("pointerdown", down);
      element.removeEventListener("pointermove", move);
      element.removeEventListener("pointerup", up);
      element.removeEventListener("pointercancel", up);
      element.removeEventListener("wheel", wheel);
      element.removeEventListener("contextmenu", menu);
    },
  };
}
