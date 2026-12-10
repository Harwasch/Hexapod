/**
 * The story's camera and choreography: story progress q (0..1, paced by pacer.ts) decides
 * everything else, so any q renders the same frame however it was reached. The chapters are
 * the scenario's beats (scenario.ts); the aerials are the scenario's, the chase beside the
 * robot and the flights between are the engine's.
 *
 * Pure apart from the reusable vectors it writes into; nothing here allocates per frame.
 */
import { Vector3 } from "three";
import { clamp, lerp, smooth } from "../world/noise";
import type { Plan, RoverState } from "../world/plan";
import type { Aerial, Beats, Fit } from "./scenario";

export interface Shot {
  pos: Vector3;
  look: Vector3;
  /** Vertical field of view, degrees, already fitted to the aspect. */
  fov: number;
  /** Where the shadow map should sit, and its half-size. */
  focus: Vector3;
  radius: number;
}

export const makeShot = (): Shot => ({
  pos: new Vector3(),
  look: new Vector3(),
  fov: 30,
  focus: new Vector3(),
  radius: 10,
});

const easeInOut = (u: number) => {
  const x = clamp(u);
  return x * x * x * (x * (x * 6 - 15) + 10);
};
const easeOut = (u: number) => 1 - (1 - clamp(u)) ** 3;

/** 0 on landscape (aspect >= 1.6), 1 on a tall phone (aspect <= 0.46). */
export function portraitness(aspect: number): number {
  return clamp((1.6 - aspect) / (1.6 - 0.46));
}

/**
 * A field of view authored for a 16:10 frame, opened up for a narrower one: `keep` is how much
 * of the authored horizontal view survives (1 keeps all of it, 0 keeps the vertical fov).
 */
export function fitFov(fov: number, aspect: number, keep: number): number {
  if (aspect >= 1.6) return fov;
  const t = Math.tan((fov * Math.PI) / 360) * (1.6 / aspect) ** keep;
  return (Math.atan(t) * 360) / Math.PI;
}

/** Interpolates two vertical fovs as a zoom lens does: linear in tan(fov/2). */
function lerpFov(a: number, b: number, u: number): number {
  const ta = Math.tan((a * Math.PI) / 360);
  const tb = Math.tan((b * Math.PI) / 360);
  return (Math.atan(lerp(ta, tb, u)) * 360) / Math.PI;
}

export interface Timeline {
  /** Sim time at the end of the chase. */
  chaseT: number;
  duration: number;
}

/** Simulation time for progress q. Continuous in value and speed across the beat seams. */
export function timeAt(q: number, tl: Timeline, beats: Beats): number {
  if (q <= beats.descend) return 0;
  const chaseLen = beats.chase - beats.descend;
  if (q <= beats.chase) return tl.chaseT * ((q - beats.descend) / chaseLen);
  if (q >= beats.pull) return tl.duration;
  const u = (q - beats.chase) / (beats.pull - beats.chase);
  const rest = tl.duration - tl.chaseT;
  // Starts at the chase's speed, then sweeps through the rest of the pass and eases to a stop.
  const a = clamp(((tl.chaseT / chaseLen) * (beats.pull - beats.chase)) / rest, 0, 1);
  const s = u * u * (3 - 2 * u);
  return tl.chaseT + rest * (a * u + (1 - a) * s);
}

/** Sim time where the chase hands over to the pull-back: the robot at x on the first row. */
export function chaseUntil(plan: Plan, x: number): number {
  for (const s of plan.segments) {
    if (s.kind === "drive" && s.row === 0 && s.x0 <= x && s.x1 >= x) {
      return s.t0 + (x - s.x0);
    }
  }
  return 80;
}

/** Headline opacity: full over the aerial, gone as the descent gets going. */
export const headlineAt = (q: number, beats: Beats) =>
  1 - smooth(beats.hold * 0.6, beats.hold + 0.06, q);
/** Counters and their scrim: in as the camera reaches the ground. */
export const hudAt = (q: number, beats: Beats) =>
  smooth(beats.descend - 0.05, beats.descend + 0.01, q);
/** The mapped overlay: in as the chase ends, so the climb has the map as its subject. */
export const surveyAt = (q: number, beats: Beats) =>
  smooth(beats.chase - 0.015, beats.chase + 0.04, q) *
  (0.85 + 0.15 * smooth(beats.pull - 0.05, beats.pull, q));
/** Radius (m) of the map drawn outward from the rover: from nothing to the whole swath. */
export const surveyRadiusAt = (q: number, beats: Beats) =>
  4 + 216 * smooth(beats.chase - 0.015, beats.pull - 0.03, q) ** 1.6;
/** The rover's beacon: on over the aerial and the descent, off once the camera is beside it. */
export const beaconAt = (q: number, beats: Beats) =>
  smooth(0.01, beats.hold + 0.02, q) * (1 - smooth(beats.descend - 0.07, beats.descend - 0.02, q));
/** Haze over the opening: thinner (crisper, warmer) over the aerial, normal by the ground. */
export const hazeAt = (q: number, beats: Beats) =>
  lerp(0.55, 1, smooth(beats.hold, beats.descend - 0.05, q));

type Ground = (x: number, z: number) => number;

interface Pose {
  pos: Vector3;
  look: Vector3;
  fov: number;
}

const pose = (): Pose => ({ pos: new Vector3(), look: new Vector3(), fov: 30 });

/**
 * Camera poses. Aerials are authored for 16:10 and pulled back and opened up for a phone;
 * the chase is authored around the rover's own frame.
 */
export class Rig {
  private readonly a = pose();
  private readonly b = pose();
  private readonly endState: RoverState;
  private readonly fwd = new Vector3();
  private readonly right = new Vector3();
  private readonly v = new Vector3();

  constructor(
    private readonly ground: Ground,
    endState: RoverState,
    private readonly camera: { opening: Aerial; closing: Aerial },
    private readonly beats: Beats,
  ) {
    this.endState = { ...endState, pull: null };
  }

  /** A scenario aerial, fitted between its landscape and portrait framings. */
  private aerial(view: Aerial, aspect: number, out: Pose): Pose {
    const p = portraitness(aspect);
    const at = (f: Fit) => lerp(f[0], f[1], p);
    out.pos.set(at(view.pos[0]), at(view.pos[1]), at(view.pos[2]));
    out.look.set(at(view.look[0]), at(view.look[1]), at(view.look[2]));
    out.fov = fitFov(at(view.fov), aspect, view.keep);
    return out;
  }

  /** The first chapter: the scenario's opening aerial. */
  private opening(aspect: number, out: Pose): Pose {
    return this.aerial(this.camera.opening, aspect, out);
  }

  /** The last chapter: the scenario's closing aerial, over the finished map. */
  private closing(aspect: number, out: Pose): Pose {
    return this.aerial(this.camera.closing, aspect, out);
  }

  /** The low tracking shot: u runs 0..1 through the chase; the orbit glides front to rear. */
  private chase(u: number, s: RoverState, aspect: number, out: Pose): Pose {
    const p = portraitness(aspect);
    const fwd = this.fwd.set(Math.cos(s.heading), 0, -Math.sin(s.heading));
    const right = this.right.set(Math.sin(s.heading), 0, Math.cos(s.heading));
    const k = easeInOut(u);
    // Front three-quarter, to the side, to rear three-quarter: azimuth from the nose toward
    // the downhill side, where the camera has grass in front of it and the hill behind.
    const az = lerp(0.6, 2.2, k);
    // Framed for the hexapod: body centre 0.24 m off the ground, arm reaching to about 0.8 m.
    const dist = lerp(2.9, 3.4, k) * lerp(1, 1.32, p);
    const h = lerp(0.82, 0.95, k) + 0.25 * p;
    const rx = s.x;
    const rz = s.z;
    const cx = rx + (fwd.x * Math.cos(az) + right.x * Math.sin(az)) * dist;
    const cz = rz + (fwd.z * Math.cos(az) + right.z * Math.sin(az)) * dist;
    out.pos.set(cx, this.ground(cx, cz) + h, cz);
    // On a phone the aim sits ahead of the rover, so it holds the left-centre third with room
    // for the arm on its right.
    const lead = lerp(0.3, -0.06, k) * (1 - p) + 0.3 * p;
    const lx = rx + fwd.x * lead;
    const lz = rz + fwd.z * lead;
    out.look.set(lx, this.ground(lx, lz) + lerp(0.36, 0.42, k) + 0.12 * p, lz);
    out.fov = fitFov(lerp(32, 29, k), aspect, 0.55);
    return out;
  }

  shot(q: number, s: RoverState, aspect: number, out: Shot): Shot {
    const { a, b, ground, beats } = this;
    if (q <= beats.hold) {
      this.opening(aspect, a);
      this.copy(a, out);
      out.focus.set(0, 18, 0);
      out.radius = 110;
    } else if (q <= beats.descend) {
      const u = (q - beats.hold) / (beats.descend - beats.hold);
      this.opening(aspect, a);
      this.chase(0, s, aspect, b);
      // Across the valley high, over the oaks, swinging round to come in along the row from
      // ahead of the rover (a row-0 oak stands 7 m downhill of its start), then a crane down.
      const ctrl = this.v.copy(b.pos).addScaledVector(this.fwd, 55).addScaledVector(this.right, 4);
      this.fly(a, b, easeInOut(u / 0.72), easeInOut(u) ** 1.35, easeOut(u * 1.7), out, ctrl);
      out.fov = lerpFov(a.fov, b.fov, smooth(0.15, 0.95, u));
      const k = smooth(0.2, 1, u);
      out.focus.lerpVectors(this.v.set(0, 18, 0), b.look, k);
      out.radius = Math.exp(lerp(Math.log(110), Math.log(9), k));
    } else if (q <= beats.chase) {
      const u = (q - beats.descend) / (beats.chase - beats.descend);
      this.chase(u, s, aspect, b);
      this.copy(b, out);
      out.focus.copy(b.look);
      out.radius = 9;
    } else {
      const u = clamp((q - beats.chase) / (beats.pull - beats.chase));
      this.chase(1, this.endState, aspect, a);
      // The camera climbs from where the chase left it, still watching the rover drive on.
      a.look.set(s.x, this.ground(s.x, s.z) + 0.6, s.z);
      this.closing(aspect, b);
      // Up first, then across: the climb leads, so the map is never seen at a grazing angle.
      this.fly(a, b, easeInOut(u), easeOut(u * 1.1), easeInOut(Math.min(1, u * 1.3)), out);
      out.fov = lerpFov(a.fov, b.fov, easeInOut(u));
      const k = smooth(0, 0.6, u);
      out.focus.lerpVectors(a.look, this.v.set(0, 14, 0), k);
      out.radius = Math.exp(lerp(Math.log(9), Math.log(110), k));
    }
    // Never below the grass tops.
    const floor = ground(out.pos.x, out.pos.z) + 0.45;
    if (out.pos.y < floor) out.pos.y = floor;
    return out;
  }

  private copy(from: Pose, out: Shot) {
    out.pos.copy(from.pos);
    out.look.copy(from.look);
    out.fov = from.fov;
  }

  /**
   * From pose a to pose b: across the ground by `u`, and in height as a ratio (log) by
   * `heightU`, so a descent slows as it nears the ground the way a crane shot does.
   */
  private fly(
    a: Pose,
    b: Pose,
    u: number,
    heightU: number,
    lookU: number,
    out: Shot,
    ctrl: Vector3 | null = null,
  ) {
    // A quadratic curve across the ground when there is a control point.
    const m = 1 - u;
    const x = ctrl
      ? m * m * a.pos.x + 2 * m * u * ctrl.x + u * u * b.pos.x
      : lerp(a.pos.x, b.pos.x, u);
    const z = ctrl
      ? m * m * a.pos.z + 2 * m * u * ctrl.z + u * u * b.pos.z
      : lerp(a.pos.z, b.pos.z, u);
    const ga = this.ground(a.pos.x, a.pos.z);
    const gb = this.ground(b.pos.x, b.pos.z);
    const ha = Math.max(a.pos.y - ga, 0.3);
    const hb = Math.max(b.pos.y - gb, 0.3);
    const h = Math.exp(lerp(Math.log(ha), Math.log(hb), heightU));
    out.pos.set(x, this.ground(x, z) + h, z);
    out.look.lerpVectors(a.look, b.look, lookU);
  }
}
