/**
 * The hexapod's pose per moment, as the engine draws it (world/rover.ts update()): the root on
 * the ground under the body's centre, turned to the heading; the body over it, leaned into the
 * slope, bobbing with the gait and leaning in over a plant; the feet from the engine's own
 * gait solver (gaitAt), so a planted foot stays exactly where it landed.
 */
import {
  type Plan,
  PULL_SECONDS,
  roverAt,
  type RoverState,
  segmentAt,
  TURRET_AHEAD,
} from "../../../../apps/web/src/lab/world/plan";
import {
  FOOT_R,
  gaitAt,
  HEX,
  makeGait,
  neutralFoot,
  P,
} from "../../../../apps/web/src/lab/world/rover";
import { heightAt } from "../../../../apps/web/src/lab/world/terrain";
import { clamp, smooth } from "../../../../apps/web/src/lab/world/noise";
import { axisAngle, eulerXYZ, mul, type Q, rotate, type V } from "./quat";

/** Same as rover.ts slopeAt (not exported there). */
function slopeAt(x: number, z: number): { x: number; y: number } {
  const e = 0.35;
  return {
    x: (heightAt(x + e, z) - heightAt(x - e, z)) / (2 * e),
    y: (heightAt(x, z + e) - heightAt(x, z - e)) / (2 * e),
  };
}

/** rover.ts pullPose: the body's lean over planted feet during a pull (zero outside one). */
function pullPose(phase: number, t: number) {
  if (phase < 0) return { k: 0, dz: 0, pitch: 0, yaw: 0, shake: 0 };
  const inK = smooth(0, P.lean, phase);
  const after = Math.max(0, phase - P.up) * PULL_SECONDS;
  const strain =
    smooth(P.closed + 0.02, P.strain - 0.03, phase) *
    (1 - smooth(P.strain - 0.01, P.strain + 0.03, phase));
  return {
    k: inK - smooth(P.strain, P.back, phase),
    yaw: inK - smooth(P.up, P.back, phase),
    dz:
      -0.035 * inK +
      0.012 * smooth(P.closed, P.strain, phase) +
      0.063 * smooth(P.strain, P.up, phase) -
      0.04 * smooth(P.up + 0.02, P.back, phase) +
      0.008 * Math.sin(after * 11) * Math.exp(-after * 5) * (phase > P.up ? 1 : 0),
    pitch:
      0.09 * (inK - smooth(P.strain, P.up, phase)) -
      0.035 * smooth(P.strain, P.lifted, phase) * (1 - smooth(P.up, P.bin, phase)),
    shake: strain * Math.sin(t * 2 * Math.PI * 17) * 0.0022,
  };
}

const REACH = HEX.femur + HEX.tibia - 0.012;

export interface Foot {
  /** Ankle target, engine world frame. */
  pos: V;
  stance: boolean;
  /** Same number for the whole of one stance on one foothold. */
  hold: number;
}

export interface RobotPose {
  t: number;
  rover: RoverState;
  /** Ground point under the body's centre, engine world frame. */
  root: V;
  heading: number;
  /** Body centre and orientation, engine world frame. */
  bodyPos: V;
  bodyQuat: Q;
  feet: Foot[];
  gait: { phase: number; standing: 0 | 1; envelope: number; walking: boolean };
}

export function robotAt(plan: Plan, time: number): RobotPose {
  const t = clamp(time, 0, plan.duration);
  const state = roverAt(plan, t, {} as RoverState);
  const ch = Math.cos(state.heading);
  const sh = Math.sin(state.heading);
  const ground = heightAt(state.x, state.z);
  const gait = gaitAt(plan, t, makeGait());

  let sum = 0;
  const scratch = gait.feet[0]?.pos.clone();
  if (!scratch) throw new Error("gait has no feet");
  for (let i = 0; i < 6; i++) sum += neutralFoot(state, i, scratch).y - FOOT_R;
  const g = slopeAt(state.x, state.z);
  const slope = Math.hypot(g.x, g.y);
  let y = sum / 6 + HEX.center - 0.06 * Math.min(slope, 0.6) - ground;
  const fwdSlope = g.x * ch - g.y * sh;
  const sideSlope = g.x * sh + g.y * ch;
  let pitch = Math.atan(fwdSlope) * 0.2;
  let roll = -Math.atan(sideSlope) * 0.2;
  let lx = 0;
  let lz = 0;
  let yaw = 0;
  const env = gait.envelope;
  const lift = Math.sin(Math.PI * gait.u);
  y += env * (-0.007 * (1 - lift));
  const sway = env * 0.008 * lift * (gait.standing === 0 ? -1 : 1);
  lz += sway;
  roll += sway * 1.1;
  pitch -= env * 0.012;
  const seg = segmentAt(plan, t);
  if (seg.kind === "pull") {
    const tau = t - seg.t0;
    const k = Math.exp(-tau * 5.5);
    y -= 0.009 * Math.sin(tau * 13) * k;
    pitch -= 0.014 * Math.sin(tau * 11) * k;
  }
  const tgt = state.pull ? plan.targets[state.pull.target] : undefined;
  if (state.pull && tgt) {
    const px = (tgt.x - state.x) * ch - (tgt.z - state.z) * sh;
    const pz = (tgt.x - state.x) * sh + (tgt.z - state.z) * ch;
    const n = Math.hypot(px, pz) || 1;
    const lp = pullPose(state.pull.phase, t);
    lx += (px / n) * HEX.lean * lp.k;
    lz += (pz / n) * HEX.lean * lp.k;
    yaw += clamp(Math.atan2(-pz, px - TURRET_AHEAD) * 0.5, -0.3, 0.3) * lp.yaw;
    y += lp.dz + lp.shake;
    pitch -= lp.pitch;
  }
  const headingQ = axisAngle(0, 1, 0, state.heading);
  const bodyQuat = mul(headingQ, eulerXYZ(roll, yaw, pitch));
  const place = (ly: number) => {
    const off = rotate(headingQ, { x: lx, y: ly, z: lz });
    return { x: state.x + off.x, y: ground + off.y, z: state.z + off.z };
  };
  // Never ask a leg for more than it has: lower the body until every planted foot is in reach.
  let bodyPos = place(y);
  let drop = 0;
  const inv = { x: -bodyQuat.x, y: -bodyQuat.y, z: -bodyQuat.z, w: bodyQuat.w };
  gait.feet.forEach((f, i) => {
    const hip = HEX.hips[i] ?? HEX.hips[0];
    const local = rotate(inv, {
      x: f.pos.x - bodyPos.x,
      y: f.pos.y - bodyPos.y,
      z: f.pos.z - bodyPos.z,
    });
    const dx = local.x - hip[0];
    const dy = local.y - hip[1];
    const dz = local.z - hip[2];
    const rho = Math.hypot(dx, dz) - HEX.coxa;
    if (rho >= REACH) return;
    drop = Math.max(drop, -dy - Math.sqrt(REACH * REACH - rho * rho));
  });
  if (drop > 0) bodyPos = place(y - drop);

  const phase = ((1 - gait.standing) * 0.5 + gait.u * 0.5) % 1;
  return {
    t,
    rover: state,
    root: { x: state.x, y: ground, z: state.z },
    heading: state.heading,
    bodyPos,
    bodyQuat,
    feet: gait.feet.map((f) => ({
      pos: { x: f.pos.x, y: f.pos.y, z: f.pos.z },
      stance: f.stance,
      hold: f.hold,
    })),
    gait: { phase, standing: gait.standing, envelope: env, walking: gait.walking },
  };
}
