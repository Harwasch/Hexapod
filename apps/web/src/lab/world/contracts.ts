/**
 * The seams between the lab's parts, written first so they can be built in parallel:
 * stage + world (sky, fog, light, terrain, grass, oaks, broom), the rover and its pins, and
 * the two pages (hillside, robot-eye) that drive them from a simulation time.
 *
 * Coordinates: metres, y up. Rows run along x; the slope rises toward -z (see terrain.ts).
 * Simulation time `t` is seconds into the pass (plan.ts); the pages own the mapping from
 * scroll or the clock to `t`. Wall-clock `clock` (seconds) drives only ambient motion
 * (wind, flags, pin glow) and stops when paused.
 */
import type { Object3D, PerspectiveCamera, Scene, Vector3, WebGLRenderer } from "three";
import type { Plan, RoverState } from "./plan";

/** high: desktop GPU. mid: a recent phone. low: an older phone or software GL. */
export type Tier = "high" | "mid" | "low";

export interface StageOptions {
  canvas: HTMLCanvasElement;
  /** Forced tier (tests, ?tier=low); otherwise detected and then adapted from frame times. */
  tier?: Tier;
}

export interface Stage {
  renderer: WebGLRenderer;
  scene: Scene;
  camera: PerspectiveCamera;
  tier: Tier;
  /** Unit vector toward the sun. */
  sunDir: Vector3;
  /** Called on every rendered frame with wall-clock delta and total (paused time excluded). */
  onFrame(cb: (dt: number, clock: number) => void): void;
  /** Keeps the shadow map tight around what the camera is looking at. */
  setShadowFocus(center: Vector3, radius: number): void;
  /** Ambient motion off/on. Rendering continues on demand (call requestRender). */
  setPaused(paused: boolean): void;
  requestRender(): void;
  /** Fired once after the first frame is on screen (pages fade the poster out on this). */
  ready: Promise<void>;
  /** Measured frames per second over the last second, for the ?fps overlay and tests. */
  fps(): number;
  dispose(): void;
}

export interface Broom {
  object: Object3D;
  /** Rooted, as generated. */
  reset(): void;
  /** Places plant i at a world position (root), with uniform scale factor and lean (radians). */
  place(i: number, position: Vector3, scale: number, lean: number): void;
  hide(i: number): void;
  commit(): void;
}

export interface World {
  broom: Broom;
  /** Advances ambient motion (wind) and anything time-dependent in the scenery. */
  update(clock: number): void;
}

export interface Carried {
  target: number;
  /** World position of the plant's root while in the gripper. */
  root: Vector3;
  scale: number;
  lean: number;
}

export interface Rover {
  object: Object3D;
  /** Mast camera mount: looks along its local +x, up is +y. Robot-eye parents its camera here. */
  eye: Object3D;
  /**
   * Poses the rover for simulation time `t`: body on the terrain, arm on its pull, springs
   * stepped by dt (secondary motion). Returns the plant in the gripper, if any.
   */
  update(state: RoverState, plan: Plan, t: number, dt: number): Carried | null;
  /** Snap springs to their targets (after a scroll jump or reduced motion). */
  settle(): void;
}

export interface Pins {
  object: Object3D;
  /** Shows the pins of plants pulled by time t, with a short pop as each appears. */
  update(t: number, clock: number): void;
}
