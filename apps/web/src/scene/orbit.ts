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

/**
 * How dragging moves the view. `map` turns about the point pressed, as 3D maps do. `blender`
 * is Blender's viewport: everything turns about the centre of the view, with its mouse
 * buttons, trackpad gestures and number keys, and nothing coasts.
 */
export type Navigation = "map" | "blender";
/** Blender's turntable speed, degrees per pixel, and its step per orbit key press. */
const TURNTABLE = T.MathUtils.degToRad(0.4);
const KEY_STEP = T.MathUtils.degToRad(15);
/** One wheel notch or zoom key in Blender. */
const NOTCH = 1.2;
/** Blender's Smooth View, ms. */
const GLIDE_MS = 200;
/** Wheel events closer together than this belong to one gesture, ms. */
const GESTURE_MS = 200;

/**
 * Whether a wheel event comes from a trackpad. Browsers do not say: a wheel turns in whole
 * notches of 120 on one axis, or in lines, and a trackpad does neither.
 */
export function fromTrackpad(event: WheelEvent) {
  if (event.deltaMode !== 0) return false;
  if (event.deltaX && event.deltaY) return true;
  const turn = (event as { wheelDelta?: number }).wheelDelta;
  if (turn !== undefined && turn % 120 === 0) return Math.abs(event.deltaX || event.deltaY) < 30;
  return Math.abs(event.deltaX || event.deltaY) < 50;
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
  let mode: "orbit" | "pan" | "zoom" | "dolly" | null = null;
  let style: Navigation = "map";
  /** Where the pointer last was over the view, for keys that act on the point under it. */
  const cursor = { x: 0, y: 0, known: false };
  let glide: { from: View; to: View; began: number } | undefined;
  let wheeled = { time: -Infinity, x: 0, y: 0, trackpad: false };
  /** An Alt + middle press that has not moved: a click centres the view there. */
  let centring = false;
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
    const blender = style === "blender";
    const yaw = blender ? -dx * TURNTABLE : (-2 * Math.PI * dx) / height;
    // Dragging down looks further down, as on a map.
    const pitch = blender ? -dy * TURNTABLE : (-Math.PI * dy) / height;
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
  /** The point at the target's depth under the cursor: what Blender zooms toward. */
  function level(x: number, y: number) {
    const ray = new T.Raycaster();
    ray.setFromCamera(ndc(x, y), camera);
    const forward = camera.getWorldDirection(new T.Vector3());
    const reach =
      camera.position.distanceTo(target) / Math.max(0.1, ray.ray.direction.dot(forward));
    return ray.ray.at(reach, new T.Vector3());
  }
  /** Drag down or a negative amount moves back. The target goes along, unlike in a zoom. */
  function dolly(amount: number) {
    const step = camera.position.distanceTo(target) * amount;
    panBy(camera.position, target, camera.getWorldDirection(new T.Vector3()).multiplyScalar(step));
  }
  interface View {
    target: T.Vector3;
    /** From the target: about the vertical, above the horizon, and how far. */
    yaw: number;
    pitch: number;
    reach: number;
  }
  function view(): View {
    const from = camera.position.clone().sub(target);
    const reach = from.length();
    return {
      target: target.clone(),
      yaw: Math.atan2(from.x, from.z),
      pitch: Math.asin(T.MathUtils.clamp(from.y / Math.max(reach, 1e-6), -1, 1)),
      reach,
    };
  }
  /** Glide to a view, the short way round, continuing from where a glide under way leads. */
  function go(next: Partial<View>) {
    const from = view();
    const to = { ...(glide?.to ?? from), ...next };
    to.pitch = T.MathUtils.clamp(to.pitch, POLE - Math.PI / 2, Math.PI / 2 - POLE);
    to.yaw =
      from.yaw + T.MathUtils.euclideanModulo(to.yaw - from.yaw + Math.PI, 2 * Math.PI) - Math.PI;
    glide = { from, to, began: performance.now() };
    if (globalThis.matchMedia?.("(prefers-reduced-motion: reduce)").matches) {
      gliding(glide.began + GLIDE_MS);
      aim();
      change();
      return;
    }
    wake();
  }
  function gliding(time: number) {
    if (!glide) return false;
    const { from, to, began } = glide;
    const t = T.MathUtils.clamp((time - began) / GLIDE_MS, 0, 1);
    const s = t * t * (3 - 2 * t);
    const pitch = T.MathUtils.lerp(from.pitch, to.pitch, s);
    const yaw = T.MathUtils.lerp(from.yaw, to.yaw, s);
    const reach = T.MathUtils.lerp(from.reach, to.reach, s);
    target.lerpVectors(from.target, to.target, s);
    camera.position
      .set(Math.sin(yaw) * Math.cos(pitch), Math.sin(pitch), Math.cos(yaw) * Math.cos(pitch))
      .multiplyScalar(reach)
      .add(target);
    if (t === 1) glide = undefined;
    return t < 1;
  }
  function begin(x: number, y: number, next: NonNullable<typeof mode>) {
    mode = next;
    glide = undefined;
    pivot = style === "blender" ? target.clone() : under(x, y);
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
    let moving = gliding(time);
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
    // Focus for the keys, without the ring that tabbing here shows.
    element.dataset.pressed = "";
    element.focus({ preventScroll: true });
    element.setPointerCapture?.(event.pointerId);
    pointers.set(event.pointerId, { x: event.clientX, y: event.clientY });
    centring = false;
    if (pointers.size === 1 && style === "blender") {
      const { shiftKey: shift } = event;
      const ctrl = event.ctrlKey || event.metaKey;
      const pan = shift || (event.pointerType === "mouse" && event.button === 2);
      centring = event.altKey && event.button === 1 && !shift && !ctrl;
      begin(
        event.clientX,
        event.clientY,
        shift && ctrl ? "dolly" : ctrl ? "zoom" : pan ? "pan" : "orbit",
      );
    } else if (pointers.size === 1) {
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
  function blur() {
    // Switching apps or taking a screenshot blurs the page while this keeps the focus.
    if (document.activeElement === element) return;
    delete element.dataset.pressed;
  }
  function move(event: PointerEvent) {
    Object.assign(cursor, { x: event.clientX, y: event.clientY, known: true });
    const previous = pointers.get(event.pointerId);
    if (!previous || !mode) return;
    if (pointers.size === 1) {
      const dx = event.clientX - previous.x,
        dy = event.clientY - previous.y;
      previous.x = event.clientX;
      previous.y = event.clientY;
      if (dx || dy) centring = false;
      if (mode === "zoom") zoom(Math.exp(dy * 0.01), target.clone());
      else if (mode === "dolly") dolly(-dy * 0.01);
      else if (mode === "orbit") {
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
    if (centring) go({ target: under(event.clientX, event.clientY) });
    centring = false;
    if (style === "blender") {
      coast.yaw = coast.pitch = 0;
      coast.pan.set(0, 0, 0);
    }
    // Held still before letting go: stop where it is, no drift.
    if (!moved || event.timeStamp - moved > RELEASE_MS) {
      coast.yaw = coast.pitch = 0;
      coast.pan.set(0, 0, 0);
    }
    wake();
  }
  function wheel(event: WheelEvent) {
    event.preventDefault();
    glide = undefined;
    const same =
      event.timeStamp - wheeled.time < GESTURE_MS &&
      Math.hypot(event.clientX - wheeled.x, event.clientY - wheeled.y) < 6;
    wheeled = {
      time: event.timeStamp,
      // One gesture zooms toward one point, and asks for it once: finding it reads the surface.
      x: same ? wheeled.x : event.clientX,
      y: same ? wheeled.y : event.clientY,
      trackpad: same ? wheeled.trackpad : fromTrackpad(event),
    };
    if (style === "blender") {
      // A pinch arrives as a wheel with Ctrl held.
      const pinched = event.ctrlKey || event.metaKey;
      if (wheeled.trackpad && !pinched) {
        const dx = -event.deltaX,
          dy = -event.deltaY;
        if (event.shiftKey) {
          depth = camera.position.distanceTo(target);
          slide(dx, dy);
        } else {
          pivot = target.clone();
          rotate(dx, dy);
        }
        aim();
        change();
        return;
      }
      const factor = wheeled.trackpad
        ? Math.exp(event.deltaY * 0.01)
        : NOTCH ** Math.sign(event.deltaY);
      zoom(factor, level(event.clientX, event.clientY));
      aim();
      change();
      return;
    }
    const lines = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 400 : 1;
    const amount = T.MathUtils.clamp(event.deltaY * lines, -400, 400);
    if (!same) zoomPoint.copy(under(event.clientX, event.clientY));
    coast.zoom += amount * 0.0022;
    wake();
  }
  /** A middle press starts Windows' scroll mode unless its mousedown is taken. */
  function middle(event: MouseEvent) {
    if (event.button === 1) event.preventDefault();
  }
  /** Blender's view keys, on the number pad or the number row. Whether one was handled. */
  function key(event: KeyboardEvent) {
    if (style !== "blender" || event.altKey) return false;
    const name = event.code.replace(/^(Numpad|Digit)/, "");
    const ctrl = event.ctrlKey || event.metaKey;
    const now = glide?.to ?? view();
    const { yaw, pitch } = now;
    const other = ctrl ? Math.PI : 0;
    /** Orbit a step right and up; with Ctrl, pan instead. */
    const step = (right: number, up: number) => {
      if (!ctrl) {
        go({ yaw: yaw + right * KEY_STEP, pitch: pitch + up * KEY_STEP });
        return;
      }
      depth = camera.position.distanceTo(target);
      slide(-right * 40, up * 40);
      aim();
      change();
    };
    if (name === "1") go({ yaw: other, pitch: 0 });
    else if (name === "3") go({ yaw: Math.PI / 2 + other, pitch: 0 });
    else if (name === "7") go({ yaw: 0, pitch: ctrl ? -Math.PI / 2 : Math.PI / 2 });
    else if (name === "9") go({ yaw: yaw + Math.PI, pitch: -pitch });
    else if (name === "4") step(-1, 0);
    else if (name === "6") step(1, 0);
    else if (name === "8") step(0, 1);
    else if (name === "2") step(0, -1);
    else if (name === "Period" || name === "Decimal") {
      if (cursor.known) go({ target: under(cursor.x, cursor.y) });
    } else return false;
    return true;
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
  element.addEventListener("mousedown", middle);
  element.addEventListener("blur", blur);

  return {
    target,
    state,
    key,
    /** Stop an in-flight gesture before another camera takes over. */
    stop() {
      cancelAnimationFrame(frame);
      frame = ticked = 0;
      pointers.clear();
      mode = null;
      glide = undefined;
      coast.yaw = coast.pitch = coast.zoom = 0;
      coast.pan.set(0, 0, 0);
    },
    /** Visit a registered camera without changing the saved Home position. */
    visit(pose: number[]) {
      const previous = view();
      const position = new T.Vector3().fromArray(pose);
      const back = new T.Vector3(0, 0, 1).applyQuaternion(
        new T.Quaternion().fromArray(pose, 3).normalize(),
      );
      this.stop();
      go({
        target: position.sub(back),
        yaw: Math.atan2(back.x, back.z),
        pitch: Math.asin(T.MathUtils.clamp(back.y, -1, 1)),
        reach: 1,
      });
      return () => {
        this.stop();
        go(previous);
      };
    },
    /** Blender turns about the centre of the view, so that centre moves onto what is seen there. */
    navigation(next: Navigation) {
      if (next === style) return;
      style = next;
      coast.yaw = coast.pitch = coast.zoom = 0;
      coast.pan.set(0, 0, 0);
      glide = undefined;
      const seen = next === "blender" ? pick(new T.Vector2()) : null;
      if (seen && seen.distanceTo(camera.position) >= state.minDistance) target.copy(seen);
    },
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
      glide = undefined;
      aim();
    },
    saveState() {
      saved.position.copy(camera.position);
      saved.target.copy(target);
    },
    reset() {
      glide = undefined;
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
      element.removeEventListener("mousedown", middle);
      element.removeEventListener("blur", blur);
    },
  };
}
