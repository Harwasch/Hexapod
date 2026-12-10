/**
 * Per-frame cameras for both crops. The opening aerial, the descent and the chase are the
 * engine's own Rig (engine/rig.ts) at the matching story progress; the overview is a new climb
 * (the research's fix: height eased in and out over the first 70% instead of front-loaded),
 * from the chase's last pose to the scenario's closing aerial.
 */
import { makeShot, Rig } from "../../../../apps/web/src/lab/engine/rig";
import { restoration } from "../../../../apps/web/src/lab/usecases/restoration";
import { type RoverState } from "../../../../apps/web/src/lab/world/plan";
import { heightAt } from "../../../../apps/web/src/lab/world/terrain";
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

export class Cameras {
  private readonly rig: Rig;
  constructor(endState: RoverState) {
    this.rig = new Rig(heightAt, endState, restoration.camera, beats);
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
   * eased out, all of it up front), the aim handing over from the robot to the closing
   * aerial's.
   */
  overview(u: number, s: RoverState, end: RoverState, crop: Crop): Cam {
    const a = this.chase(1, end, crop);
    const b = this.closing(s, crop);
    const robot = { x: s.x, y: heightAt(s.x, s.z) + 0.6, z: s.z };
    const k = clamp(u / 0.06);
    const lookA = {
      x: lerp(a.look.x, robot.x, k),
      y: lerp(a.look.y, robot.y, k),
      z: lerp(a.look.z, robot.z, k),
    };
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
