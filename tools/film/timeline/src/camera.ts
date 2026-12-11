/**
 * Per-frame cameras for both crops. The opening aerial, the descent and the chase are the
 * engine's own Rig (engine/rig.ts) at the matching story progress; the overview is a new climb
 * (the research's fix: height eased in and out over the first 70% instead of front-loaded),
 * from the chase's last pose to the scenario's closing aerial.
 */
import { makeShot, Rig } from "../../../../apps/web/src/lab/engine/rig";
import type { Aerial, Fit } from "../../../../apps/web/src/lab/engine/scenario";
import { restoration } from "../../../../apps/web/src/lab/usecases/restoration";
import { type RoverState } from "../../../../apps/web/src/lab/world/plan";
import { heightAt, proceduralHeight } from "../../../../apps/web/src/lab/world/terrain";
import { clamp, lerp } from "../../../../apps/web/src/lab/world/noise";
import { type V } from "./quat";

export const CROPS = {
  wide: { width: 1920, height: 1080 },
  tall: { width: 1080, height: 1920 },
} as const;
export type Crop = keyof typeof CROPS;
export const aspectOf = (c: Crop) => CROPS[c].width / CROPS[c].height;

export interface Cam {
  pos: V;
  look: V;
  /** Vertical field of view, degrees. */
  fov: number;
}

const easeInOut = (u: number) => {
  const x = clamp(u);
  return x * x * x * (x * (x * 6 - 15) + 10);
};
/** A gentler ease in and out (cubic): the climb gets going sooner than with the quintic. */
const smoothstep = (u: number) => {
  const x = clamp(u);
  return x * x * (3 - 2 * x);
};

function lerpFov(a: number, b: number, u: number): number {
  const ta = Math.tan((a * Math.PI) / 360);
  const tb = Math.tan((b * Math.PI) / 360);
  return (Math.atan(lerp(ta, tb, u)) * 360) / Math.PI;
}

const beats = restoration.beats;

/**
 * A scenario aerial moved onto the ground the film stands on: the camera and its aim rise or
 * fall with the ground under the aim (the swath), so the shot keeps its angle and distance to
 * the work whatever the real terrain's height there; then, if a ridge between them would hide
 * the aim, the camera climbs (keeping its aim) until the line of sight clears it by 3 m.
 */
export function onGround(view: Aerial): Aerial {
  const pos = view.pos.map((f) => [...f]) as [number, number][];
  const look = view.look.map((f) => [...f]) as [number, number][];
  for (const k of [0, 1] as const) {
    const lx = look[0]?.[k] ?? 0;
    const lz = look[2]?.[k] ?? 0;
    const d = heightAt(lx, lz) - proceduralHeight(lx, lz);
    (look[1] as number[])[k] = (look[1]?.[k] ?? 0) + d;
    (pos[1] as number[])[k] = (pos[1]?.[k] ?? 0) + d;
    const p = { x: pos[0]?.[k] ?? 0, y: pos[1]?.[k] ?? 0, z: pos[2]?.[k] ?? 0 };
    const l = { x: lx, y: look[1]?.[k] ?? 0, z: lz };
    (pos[1] as number[])[k] = p.y + climbToSee(p, l, 3);
  }
  const fit = (a: number[][]) => a.map((f) => [f[0] ?? 0, f[1] ?? 0] as Fit) as [Fit, Fit, Fit];
  return { ...view, pos: fit(pos), look: fit(look) };
}

/**
 * How far the camera at p must rise for the ground between it and l to stay `margin` below the
 * line of sight, over the first 85% of it (the last stretch is the aim's own ground).
 */
export function climbToSee(p: V, l: V, margin: number): number {
  let need = 0;
  for (let i = 1; i <= 170; i++) {
    const t = i / 200;
    const x = p.x + (l.x - p.x) * t;
    const z = p.z + (l.z - p.z) * t;
    const ray = p.y + (l.y - p.y) * t;
    // Raising the camera by r raises the ray here by r * (1 - t).
    need = Math.max(need, (heightAt(x, z) + margin - ray) / (1 - t));
  }
  return Math.max(0, need);
}

export class Cameras {
  private readonly rig: Rig;
  constructor(endState: RoverState) {
    const camera = {
      opening: onGround(restoration.camera.opening),
      closing: onGround(restoration.camera.closing),
    };
    this.rig = new Rig(heightAt, endState, camera, beats);
  }

  private shot(q: number, s: RoverState, crop: Crop): Cam {
    const out = this.rig.shot(q, s, aspectOf(crop), makeShot());
    return {
      pos: { x: out.pos.x, y: out.pos.y, z: out.pos.z },
      look: { x: out.look.x, y: out.look.y, z: out.look.z },
      fov: out.fov,
    };
  }

  opening(s: RoverState, crop: Crop): Cam {
    return this.shot(0, s, crop);
  }

  /** u 0..1 through the descent: the engine's flight from the aerial down beside the robot. */
  descent(u: number, s: RoverState, crop: Crop): Cam {
    return this.shot(beats.hold + (beats.descend - beats.hold) * u, s, crop);
  }

  /** u 0..1 through the chase: the engine's orbit, front three-quarter to rear three-quarter. */
  chase(u: number, s: RoverState, crop: Crop): Cam {
    return this.shot(beats.descend + (beats.chase - beats.descend) * u, s, crop);
  }

  closing(s: RoverState, crop: Crop): Cam {
    return this.shot(1, s, crop);
  }

  /**
   * u 0..1 through the overview: across the ground eased over 85% of it, the height (as a
   * ratio, like a crane) eased in and out over the first 70% (scroll-ux.md; the engine's climb
   * eased out, all of it up front), the aim gliding from where the chase left the robot to the
   * closing aerial's. The aim never follows the robot here: it sweeps the rows at up to 8 rows/s
   * (hundreds of m/s along a row), and tracking it whip-panned the camera 2-8 degrees a frame.
   */
  overview(u: number, end: RoverState, crop: Crop): Cam {
    const a = this.chase(1, end, crop);
    const b = this.closing(end, crop);
    const lookA = a.look;
    const across = smoothstep(u / 0.85);
    const x = lerp(a.pos.x, b.pos.x, across);
    const z = lerp(a.pos.z, b.pos.z, across);
    const ha = Math.max(a.pos.y - heightAt(a.pos.x, a.pos.z), 0.3);
    const hb = Math.max(b.pos.y - heightAt(b.pos.x, b.pos.z), 0.3);
    const h = Math.exp(lerp(Math.log(ha), Math.log(hb), smoothstep(u / 0.7)));
    const lookU = smoothstep(u / 0.75);
    const y = Math.max(heightAt(x, z) + h, heightAt(x, z) + 0.45);
    return {
      pos: { x, y, z },
      look: {
        x: lerp(lookA.x, b.look.x, lookU),
        y: lerp(lookA.y, b.look.y, lookU),
        z: lerp(lookA.z, b.look.z, lookU),
      },
      fov: lerpFov(a.fov, b.fov, easeInOut(u / 0.8)),
    };
  }

  /** u 0..1 through the end: a slow rise off the finished map, into the prices. */
  end(u: number, s: RoverState, crop: Crop): Cam {
    const b = this.closing(s, crop);
    const k = easeInOut(u);
    return {
      pos: { ...b.pos, y: b.pos.y + 6 * k },
      look: { ...b.look, y: b.look.y + 2 * k },
      fov: b.fov,
    };
  }
}
