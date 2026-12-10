/**
 * A use case for the story engine: everything that differs between one field service's 3D
 * hero and another's, as data, plus a few custom actions. The engine (story.ts) owns the
 * stage, the world, the robot, the camera rig, the pacing and the overlay; a scenario says
 * what to show with them.
 *
 * Pure data: page markup (rendered in Node at build time) reads it without loading three.js.
 * The parts that need the 3D world are named by key and resolved by the engine (plans.ts) or
 * live in the use case's actions module, loaded with the 3D chunk.
 */
import type { OfferSlug } from "../../offers/config";

/** A value authored for a 16:10 landscape frame and for a tall phone frame. */
export type Fit = readonly [landscape: number, portrait: number];

/** A fixed aerial camera: where it is, what it looks at, its lens. */
export interface Aerial {
  pos: readonly [Fit, Fit, Fit];
  look: readonly [Fit, Fit, Fit];
  /** Vertical field of view (degrees) for 16:10 and for a phone. */
  fov: Fit;
  /** How much of the authored horizontal view a narrower frame keeps (rig.ts fitFov). */
  keep: number;
}

/**
 * The story's chapters as progress points (0..1 of the story):
 *   hold     .. hold      the wide aerial, the headline over the sky
 *   descend  .. descend   down to the robot at the start of the work, the lens widens
 *   chase    .. chase     the low tracking shot beside the robot; progress maps to sim time
 *   pull     .. pull      back up to the air while the work runs to its end
 *   map      .. 1         the finished map, held
 */
export interface Beats {
  hold: number;
  descend: number;
  chase: number;
  pull: number;
}

export interface Counter {
  /** Which number the engine computes for it (story.ts). */
  key: "removed" | "acres";
  label: string;
  /** Shown before the 3D runs and in the still (reduced motion, no WebGL): the end state. */
  final: string;
}

export interface Scenario {
  /** Names the poster frames: /lab/<poster>-{tall,wide}.webp. */
  poster: string;
  /** The one headline, over the opening aerial. */
  headline: string;
  /** Accessible name of the stage. */
  label: string;
  /** Pinned-stage scroll length on landscape and on portrait screens (CSS lengths). */
  story: { wide: string; tall: string };
  /** Seconds the whole story takes at the fixed scroll pace. */
  duration: number;
  /** Chapter rest points a stopping scroll glides onto. */
  rests: readonly number[];
  beats: Beats;
  /** The work plan (plants, swath, rows), by key: plans.ts. */
  plan: "hillside-broom";
  /** The plant model the world draws and the robot removes. */
  plant: "broom";
  /** Where the chase hands over to the pull-back: the robot's x on the first row. */
  chaseUntilX: number;
  camera: { opening: Aerial; closing: Aerial };
  /** The mapped overlay drawn over the finished work. */
  map: { ink: readonly [number, number, number]; glow: readonly [number, number, number] };
  counters: readonly Counter[];
  /** The offer this hero sells: its price block and reservation form follow the stage. */
  offer: OfferSlug;
}
