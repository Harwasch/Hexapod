import type { components } from "@twin/contracts";
import { MathUtils, type PerspectiveCamera, Quaternion, Vector3 } from "three";
import type { orbit } from "../orbit";

type Camera = components["schemas"]["DrawCamera"];

/** Inscribe the largest centred 16:9 rectangle in the stage (CSS pixels). Its
 * scale s is CSS pixels per picture pixel. Keep the optical axis and divide
 * the stage focal length by s, so a pixel sees the very same ray in both. */
export function capture(camera: PerspectiveCamera, width: number, height: number): Camera {
  const scale = Math.min(width / 1280, height / 720);
  const f = height / (2 * Math.tan(MathUtils.degToRad(camera.getEffectiveFOV() / 2)) * scale);
  return {
    pose: [...camera.position.toArray(), ...camera.quaternion.toArray()],
    width: 1280,
    height: 720,
    fx: f,
    fy: f,
    cx: 640,
    cy: 360,
  };
}

/** Invert capture at the new size. Sensor cameras can also have unequal
 * focal lengths and an off-centre principal point. Three's Y points up. */
export function project(camera: PerspectiveCamera, width: number, height: number, frame: Camera) {
  const scale = Math.min(width / frame.width, height / frame.height);
  camera.fov = MathUtils.radToDeg(2 * Math.atan(height / (2 * scale * frame.fy)));
  camera.aspect = (width * frame.fy) / (height * frame.fx);
  camera.updateProjectionMatrix();
  const matrix = camera.projectionMatrix;
  matrix.elements[8] = (scale * (frame.width - 2 * frame.cx)) / width;
  matrix.elements[9] = (scale * (2 * frame.cy - frame.height)) / height;
  camera.projectionMatrixInverse.copy(matrix).invert();
}

export function drawCamera(
  camera: PerspectiveCamera,
  controls: ReturnType<typeof orbit>,
  host: HTMLElement,
  canvas: HTMLCanvasElement,
  invalidate: () => void,
) {
  const fov = camera.fov;
  const videos = new Map<string, HTMLVideoElement>();
  let observe: (() => void) | undefined;
  let frame: Camera | undefined;
  let flight = 0;
  let moved: (() => void) | undefined;
  let painted: (() => void) | undefined;

  function resize() {
    const width = Math.max(1, host.clientWidth);
    const height = Math.max(1, host.clientHeight);
    if (frame) project(camera, width, height, frame);
    else {
      camera.fov = fov;
      camera.aspect = width / height;
      camera.updateProjectionMatrix();
    }
    invalidate();
  }

  function release() {
    cancelAnimationFrame(flight);
    canvas.inert = false;
    frame = moved = painted = undefined;
    resize();
  }

  return {
    capture: () => capture(camera, host.clientWidth, host.clientHeight),
    resize() {
      const before = camera.aspect;
      resize();
      if (before !== camera.aspect) observe?.();
    },
    videos,
    watch(change: () => void, touch: () => void) {
      observe = change;
      for (const event of ["pointerdown", "wheel", "keydown"])
        canvas.addEventListener(event, touch);
      return () => {
        observe = undefined;
        for (const event of ["pointerdown", "wheel", "keydown"])
          canvas.removeEventListener(event, touch);
      };
    },
    moved() {
      moved?.();
      observe?.();
    },
    painted() {
      painted?.();
      painted = undefined;
    },
    /** Hold through submission and polling. A result lets orbit take over on
     * the first movement. Reveal pixels only after the destination was drawn. */
    show(next: Camera, onMove?: () => void, onPaint?: () => void) {
      controls.stop();
      canvas.inert = !onMove;
      moved = onMove;
      frame = next;
      const from = camera.position.clone();
      const rotation = camera.quaternion.clone();
      const to = new Vector3().fromArray(next.pose);
      const end = new Quaternion().fromArray(next.pose, 3).normalize();
      const reach = from.distanceTo(controls.target);
      const start = performance.now();
      const fly =
        (!from.equals(to) || rotation.angleTo(end) > 0) &&
        !matchMedia("(prefers-reduced-motion: reduce)").matches;
      function step(now: number) {
        const t = fly ? MathUtils.smoothstep(now - start, 0, 300) : 1;
        camera.position.lerpVectors(from, to, t);
        camera.quaternion.slerpQuaternions(rotation, end, t);
        camera.updateMatrixWorld();
        camera.getWorldDirection(controls.target).multiplyScalar(reach).add(camera.position);
        if (t < 1) flight = requestAnimationFrame(step);
        else painted = onPaint;
        invalidate();
      }
      resize();
      step(start);
      return release;
    },
  };
}
export type DrawCamera = ReturnType<typeof drawCamera>;
