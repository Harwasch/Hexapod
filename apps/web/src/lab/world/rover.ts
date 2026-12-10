import {
  BoxGeometry,
  type BufferGeometry,
  CanvasTexture,
  Color,
  CylinderGeometry,
  DoubleSide,
  ExtrudeGeometry,
  Group,
  IcosahedronGeometry,
  InstancedMesh,
  type Material,
  Matrix4,
  Mesh,
  MeshBasicMaterial,
  MeshPhysicalMaterial,
  MeshStandardMaterial,
  Object3D,
  PlaneGeometry,
  Quaternion,
  Shape,
  SphereGeometry,
  SRGBColorSpace,
  Vector2,
  Vector3,
  Euler,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

import { CONTACT_OCCLUDER } from "./atmosphere";
import type { Carried, Rover, Tier } from "./contracts";
import { contactDisc } from "./kit";
import type { Slicer } from "./ground";
import { clamp, ease, lerp, smooth } from "./noise";
import {
  type Plan,
  PULL_SECONDS,
  PULLED_AT,
  pulledBy,
  ROW_SPACING,
  roverAt,
  type RoverState,
  type Segment,
  TURRET_AHEAD,
} from "./plan";
import { heightAt } from "./terrain";

/*
 * Rangehand RH-07: a medium hexapod with the FA-2 arm on its front deck, modelled in code.
 * Proportions from hardware/arm/data/hexapod.yaml (the H-M12 reference host) and the arm's
 * selected design (hardware/arm/design/selected.yaml, "balanced").
 *
 * Body frame: x forward, y up, z to the right; the body group's origin is the body's centre.
 * The rover object's origin is on the ground under the centre, turned to the heading.
 */

/** The reference hexapod (yaml y is to the left; here z is to the right, so z = -y). */
export const HEX = {
  length: 0.56,
  width: 0.3,
  thickness: 0.1,
  /** Nominal height of the body centre above the ground. */
  center: 0.24,
  coxa: 0.06,
  femur: 0.18,
  tibia: 0.26,
  /** Hip (coxa) joints, body frame: front-left, mid-left, rear-left, rear-right, mid-right, front-right. */
  hips: [
    [0.24, -0.02, -0.12],
    [0.0, -0.02, -0.15],
    [-0.24, -0.02, -0.12],
    [-0.24, -0.02, 0.12],
    [0.0, -0.02, 0.15],
    [0.24, -0.02, 0.12],
  ],
  /** Feet in the nominal stance, body frame (x, z), same order. */
  feet: [
    [0.4, -0.31],
    [0.0, -0.45],
    [-0.4, -0.31],
    [-0.4, 0.31],
    [0.0, 0.45],
    [0.4, 0.31],
  ],
  /** Body motion with the feet planted (body_motion in the yaml). */
  lean: 0.12,
} as const;

/** Alternating tripods: front-left, rear-left, mid-right; and the other three. */
export const TRIPOD = [0, 1, 0, 1, 0, 1] as const;
/** Radius of a foot's rubber pad: the ankle stands this far above the ground. */
export const FOOT_R = 0.016;
/** Longest leg reach (coxa end to ankle) the body allows itself, a little short of straight. */
const REACH = HEX.femur + HEX.tibia - 0.012;
/** Longest half-cycle of the gait, metres of body travel: one tripod's stance. */
export const STRIDE = 0.24;
/** Turning counts toward the gait as a walk of this radius (the feet's distance from centre). */
const TURN_R = 0.45;

/** The FA-2 arm: upper arm and forearm, shoulder above the turret ring, wrist to grasp. */
export const ARM = { L1: 0.31, L2: 0.37, SHOULDER: 0.16, GRASP: 0.15 } as const;
/** The gripper closes on the stem this far above the root: at its base. */
export const GRASP_HEIGHT = 0.06;
const DECK = HEX.thickness / 2;
const BIN = { x: -0.07, floor: DECK, rim: DECK + 0.075, w: 0.25, d: 0.24 } as const;
/** Mast camera: base on the rear right of the deck, head this high above the body centre. */
export const MAST = { x: -0.24, z: 0.1, head: DECK + 0.4 } as const;

/** Phase marks inside one pull (fractions of PULL_SECONDS). */
export const P = {
  lean: 0.16,
  hover: 0.19,
  grip: 0.3,
  closed: 0.36,
  strain: 0.47,
  lifted: PULLED_AT,
  up: 0.6,
  bin: 0.78,
  release: 0.8,
  open: 0.85,
  back: 0.86,
} as const;

// ---------------------------------------------------------------------------------------------
// Inverse kinematics (pure)

export interface ArmAngles {
  /** Turret rotation about its vertical axis; 0 points the arm along body +x. */
  yaw: number;
  /** Upper-arm elevation above the turret's horizontal, radians. */
  shoulder: number;
  /** Elbow bend: 0 is a straight arm; positive folds the forearm down. */
  bend: number;
}

/**
 * Two-link planar IK, elbow (or knee) up. `r` is the end's distance out along the plane from
 * the first joint, `h` its height above it. Points beyond the reach are pulled onto its edge, so
 * the result is always finite.
 */
export function solveArm(
  r: number,
  h: number,
  out: ArmAngles,
  L1: number = ARM.L1,
  L2: number = ARM.L2,
) {
  const raw = Math.hypot(r, h);
  const d = clamp(raw, Math.abs(L1 - L2) + 1e-4, L1 + L2 - 1e-4);
  const line = raw > 1e-9 ? Math.atan2(h, r) : 0;
  const a = Math.acos(clamp((L1 * L1 + d * d - L2 * L2) / (2 * L1 * d), -1, 1));
  const inner = Math.acos(clamp((L1 * L1 + L2 * L2 - d * d) / (2 * L1 * L2), -1, 1));
  out.shoulder = line + a;
  out.bend = Math.PI - inner;
  return out;
}

/** Forward kinematics of the planar chain: the wrist's (r, h) from the shoulder axis. */
export function wristOf(a: ArmAngles, out = new Vector2(), L1 = ARM.L1, L2 = ARM.L2): Vector2 {
  const f = a.shoulder - a.bend;
  return out.set(
    L1 * Math.cos(a.shoulder) + L2 * Math.cos(f),
    L1 * Math.sin(a.shoulder) + L2 * Math.sin(f),
  );
}

/**
 * Joint angles that put the grasp point at `p` (turret frame: the yaw axis is y, its origin the
 * turret ring) with the gripper hanging along `down` (world down in the same frame).
 */
export function aimArm(p: Vector3, down: Vector3, out: ArmAngles, yaw?: number): ArmAngles {
  const y = yaw ?? Math.atan2(-p.z, p.x);
  const c = Math.cos(y);
  const s = Math.sin(y);
  const radial = p.x * c - p.z * s;
  let dr = down.x * c - down.z * s;
  let dy = down.y;
  const n = Math.hypot(dr, dy) || 1;
  dr /= n;
  dy /= n;
  solveArm(radial - ARM.GRASP * dr, p.y - ARM.GRASP * dy - ARM.SHOULDER, out);
  out.yaw = y;
  return out;
}

/** In-plane angle (from the arm's radial, toward up) of `down` for a turret yaw. */
function downAngle(down: Vector3, yaw: number) {
  const dr = down.x * Math.cos(yaw) - down.z * Math.sin(yaw);
  return Math.atan2(down.y, dr);
}

// ---------------------------------------------------------------------------------------------
// The gait (pure): an alternating tripod driven by distance walked, so a scrub replays it.

interface Walk {
  /** Gait distance at the start and end of an uninterrupted walk. */
  s0: number;
  s1: number;
  /** Swings in it (alternating tripods), and the full-length swing's share of the distance. */
  n: number;
  delta: number;
}

interface GaitTable {
  /** Gait distance at the start of each plan segment, and each segment's length. */
  segS: Float64Array;
  segLen: Float64Array;
  walks: Walk[];
}

const tables = new WeakMap<Plan, GaitTable>();

function segLength(seg: Segment): number {
  if (seg.kind === "drive") return Math.hypot(seg.x1 - seg.x0, seg.z1 - seg.z0);
  if (seg.kind === "turn") return Math.PI * (ROW_SPACING / 2 + TURN_R);
  return 0;
}

function gaitTable(plan: Plan): GaitTable {
  const cached = tables.get(plan);
  if (cached) return cached;
  const n = plan.segments.length;
  const segS = new Float64Array(n);
  const segLen = new Float64Array(n);
  const walks: Walk[] = [];
  let s = 0;
  let open = -1;
  const close = () => {
    if (open >= 0 && s - open > 1e-6) {
      const swings = Math.max(1, Math.ceil((s - open) / STRIDE)) + 1;
      walks.push({ s0: open, s1: s, n: swings, delta: (s - open) / (swings - 1) });
    }
    open = -1;
  };
  plan.segments.forEach((seg, i) => {
    const len = segLength(seg);
    segS[i] = s;
    segLen[i] = len;
    if (len > 0 && seg.t1 > seg.t0) {
      if (open < 0) open = s;
      s += len;
    } else close();
  });
  close();
  const table = { segS, segLen, walks };
  tables.set(plan, table);
  return table;
}

function segIndexAt(plan: Plan, t: number): number {
  const s = plan.segments;
  let lo = 0;
  let hi = s.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((s[mid]?.t0 ?? 0) <= t) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/** Gait distance walked by time t. */
export function gaitDistance(plan: Plan, time: number): number {
  const t = clamp(time, 0, plan.duration);
  const table = gaitTable(plan);
  const i = segIndexAt(plan, t);
  const seg = plan.segments[i];
  if (!seg) return 0;
  const f = seg.t1 > seg.t0 ? clamp((t - seg.t0) / (seg.t1 - seg.t0)) : 1;
  return (table.segS[i] ?? 0) + (table.segLen[i] ?? 0) * f;
}

const poseScratch = {} as RoverState;
/** The planar pose (x, z, heading) at gait distance s. */
function poseAtDistance(plan: Plan, s: number, out: RoverState): RoverState {
  const { segS, segLen } = gaitTable(plan);
  let lo = 0;
  let hi = segS.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((segS[mid] ?? 0) <= s) lo = mid;
    else hi = mid - 1;
  }
  // Step back off zero-length segments (pulls) to the walking segment that ends here.
  while (lo > 0 && (segLen[lo] ?? 0) === 0 && (segS[lo] ?? 0) >= s) lo--;
  const seg = plan.segments[lo];
  if (!seg) return roverAt(plan, 0, out);
  const len = segLen[lo] ?? 0;
  const f = len > 0 ? clamp((s - (segS[lo] ?? 0)) / len) : 1;
  return roverAt(plan, seg.t0 + (seg.t1 - seg.t0) * f, out);
}

const grad = new Vector2();
/** Downhill-to-uphill gradient of the ground (rise per metre) around a point. */
function slopeAt(x: number, z: number, out = grad): Vector2 {
  const e = 0.35;
  return out.set(
    (heightAt(x + e, z) - heightAt(x - e, z)) / (2 * e),
    (heightAt(x, z + e) - heightAt(x, z - e)) / (2 * e),
  );
}

/**
 * Where foot i stands for a planar pose: the nominal stance turned to the heading, shifted a
 * little uphill on a slope (so the downhill legs are not at full stretch), on the ground.
 */
export function neutralFoot(pose: RoverState, i: number, out: Vector3): Vector3 {
  const f = HEX.feet[i] ?? HEX.feet[0];
  const c = Math.cos(pose.heading);
  const s = Math.sin(pose.heading);
  const g = slopeAt(pose.x, pose.z);
  const k = Math.min(0.24, 0.07 / Math.max(g.length(), 1e-6));
  const x = pose.x + f[0] * c + f[1] * s + g.x * k;
  const z = pose.z - f[0] * s + f[1] * c + g.y * k;
  return out.set(x, heightAt(x, z) + FOOT_R, z);
}

export interface FootState {
  /** Ankle target, world. */
  pos: Vector3;
  stance: boolean;
  /** Identifies the foothold while in stance (walk and swing it landed from). */
  hold: number;
}

export interface GaitState {
  feet: FootState[];
  /** 0..1 through the current swing; the tripod standing; walk envelope (0 at stops). */
  u: number;
  standing: 0 | 1;
  envelope: number;
  walking: boolean;
}

export function makeGait(): GaitState {
  return {
    feet: Array.from({ length: 6 }, () => ({ pos: new Vector3(), stance: true, hold: 0 })),
    u: 0,
    standing: 0,
    envelope: 0,
    walking: false,
  };
}

const gFrom = new Vector3();
const gTo = new Vector3();
const minJerk = (u: number) => u * u * u * (10 + u * (-15 + 6 * u));

/** The feet at time t: planted ones exactly where they landed, swinging ones on their arc. */
export function gaitAt(plan: Plan, t: number, out: GaitState): GaitState {
  const s = gaitDistance(plan, t);
  const { walks } = gaitTable(plan);
  let lo = 0;
  let hi = walks.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if ((walks[mid]?.s0 ?? 0) <= s) lo = mid;
    else hi = mid - 1;
  }
  const w = walks[lo];
  if (!w || s >= w.s1 || s < w.s0) {
    poseAtDistance(plan, s, poseScratch);
    out.feet.forEach((foot, i) => {
      neutralFoot(poseScratch, i, foot.pos);
      foot.stance = true;
      foot.hold = -1 - lo;
    });
    out.u = 0;
    out.envelope = 0;
    out.walking = false;
    return out;
  }
  const { s0, s1, n, delta } = w;
  const b = (k: number) => (k <= 0 ? s0 : k >= n ? s1 : s0 + delta / 2 + (k - 1) * delta);
  const i = s < s0 + delta / 2 ? 0 : Math.min(n - 1, 1 + Math.floor((s - s0 - delta / 2) / delta));
  const u = clamp((s - b(i)) / Math.max(b(i + 1) - b(i), 1e-9));
  /** The foothold of foot k after swing j (j < 0: where the walk began). */
  const hold = (k: number, j: number, v: Vector3) =>
    neutralFoot(
      poseAtDistance(plan, j < 0 ? s0 : Math.min(b(j + 1) + delta / 2, s1), poseScratch),
      k,
      v,
    );
  const swinging = (i % 2) as 0 | 1;
  out.u = u;
  out.standing = (1 - swinging) as 0 | 1;
  out.envelope = smooth(0, delta / 2, s - s0) * smooth(0, delta / 2, s1 - s);
  out.walking = true;
  out.feet.forEach((foot, k) => {
    const g = TRIPOD[k] ?? 0;
    if (g === swinging) {
      hold(k, i - 2, gFrom);
      hold(k, i, gTo);
      const e = minJerk(u);
      foot.pos.lerpVectors(gFrom, gTo, e);
      const step = Math.hypot(gTo.x - gFrom.x, gTo.z - gFrom.z);
      const ground = heightAt(foot.pos.x, foot.pos.z) + FOOT_R;
      const lift = clamp(0.03 + step * 0.12, 0.03, 0.075);
      foot.pos.y = Math.max(foot.pos.y, ground) + lift * Math.sin(Math.PI * u);
      foot.stance = u <= 0 || u >= 1;
      foot.hold = lo * 1000 + (u >= 1 ? i : i - 2);
    } else {
      hold(k, i - 1, foot.pos);
      foot.stance = true;
      foot.hold = lo * 1000 + i - 1;
    }
  });
  return out;
}

// ---------------------------------------------------------------------------------------------
// Springs: secondary motion that chases the poses above.

class Spring {
  x = 0;
  v = 0;
  target = 0;
  constructor(
    private readonly w: number,
    private readonly zeta: number,
  ) {}
  step(dt: number) {
    if (dt <= 0) return;
    const n = Math.ceil(dt / (1 / 240));
    const h = dt / n;
    for (let i = 0; i < n; i++) {
      const a = this.w * this.w * (this.target - this.x) - 2 * this.zeta * this.w * this.v;
      this.v += a * h;
      this.x += this.v * h;
    }
  }
  snap() {
    this.x = this.target;
    this.v = 0;
  }
}

// ---------------------------------------------------------------------------------------------
// Materials and geometry helpers

type MatKey = "paint" | "graphite" | "rubber" | "metal" | "dark" | "glass" | "lamp" | "led";
type Mats = Record<MatKey, Material>;

function makeMaterials(): Mats {
  return {
    // Bone shell with a clear coat, the Rangehand look.
    paint: new MeshPhysicalMaterial({
      color: new Color("#ddd6c6"),
      roughness: 0.38,
      metalness: 0,
      clearcoat: 1,
      clearcoatRoughness: 0.1,
    }),
    graphite: new MeshStandardMaterial({ color: "#33373d", roughness: 0.52, metalness: 0.3 }),
    rubber: new MeshStandardMaterial({ color: "#1d1d1f", roughness: 0.93, metalness: 0 }),
    // Brushed aluminium: bright but not mirror.
    metal: new MeshStandardMaterial({ color: "#c4c7cb", roughness: 0.32, metalness: 1 }),
    dark: new MeshStandardMaterial({ color: "#4a4e55", roughness: 0.35, metalness: 0.85 }),
    glass: new MeshPhysicalMaterial({
      color: "#05070a",
      roughness: 0.04,
      metalness: 0.1,
      clearcoat: 1,
      clearcoatRoughness: 0.02,
    }),
    lamp: new MeshStandardMaterial({
      color: "#fff4e2",
      emissive: "#fff1dc",
      emissiveIntensity: 1.6,
      roughness: 0.2,
    }),
    led: new MeshStandardMaterial({
      color: "#dff6ff",
      emissive: "#bfeaff",
      emissiveIntensity: 1.8,
      roughness: 0.3,
    }),
  };
}

const m4 = new Matrix4();
const q4 = new Quaternion();
const e4 = new Euler();
const s4 = new Vector3();
const p4 = new Vector3();
const Y_UP = new Vector3(0, 1, 0);

/** Collects static pieces per material and merges them into one mesh each. */
class Parts {
  private readonly buckets = new Map<MatKey, BufferGeometry[]>();
  add(key: MatKey, geo: BufferGeometry, x = 0, y = 0, z = 0, rx = 0, ry = 0, rz = 0) {
    m4.compose(p4.set(x, y, z), q4.setFromEuler(e4.set(rx, ry, rz)), s4.set(1, 1, 1));
    return this.addM(key, geo, m4);
  }
  addM(key: MatKey, geo: BufferGeometry, matrix: Matrix4) {
    const g = geo.index ? geo.toNonIndexed() : geo.clone();
    g.applyMatrix4(matrix);
    for (const name of Object.keys(g.attributes)) {
      if (name !== "position" && name !== "normal") g.deleteAttribute(name);
    }
    const list = this.buckets.get(key) ?? [];
    list.push(g);
    this.buckets.set(key, list);
    return this;
  }
  into(parent: Object3D, mats: Mats, shadows = true) {
    for (const [key, list] of this.buckets) {
      const merged = mergeGeometries(list);
      for (const g of list) g.dispose();
      const mesh = new Mesh(merged, mats[key]);
      mesh.castShadow = shadows && key !== "lamp" && key !== "led";
      mesh.receiveShadow = true;
      mesh.name = key;
      parent.add(mesh);
    }
    this.buckets.clear();
    return parent;
  }
}

interface Detail {
  seg: number;
  box: number;
  bevel: number;
}

/** A rounded box; only the big, close-up pieces get the smoother corners. */
const rbox = (d: Detail, w: number, h: number, depth: number, r: number, smoothCorners = false) =>
  d.box < 1 && !smoothCorners
    ? new BoxGeometry(w, h, depth)
    : new RoundedBoxGeometry(
        w,
        h,
        depth,
        smoothCorners ? Math.max(1, d.box) : 1,
        Math.min(r, w / 2, h / 2, depth / 2) * 0.999,
      );

/** A side profile (x, y) extruded across z with chamfered edges, centred on z = 0. */
function profile(points: [number, number][], depth: number, bevel: number, segs: number) {
  const shape = new Shape(points.map(([x, y]) => new Vector2(x, y)));
  const g = new ExtrudeGeometry(shape, {
    depth: depth - 2 * bevel,
    bevelEnabled: true,
    bevelThickness: bevel,
    bevelSize: bevel,
    bevelOffset: -bevel,
    bevelSegments: segs,
    curveSegments: 3,
  });
  g.translate(0, 0, -(depth - 2 * bevel) / 2);
  return g;
}

/** A cylinder lying along x, from x0 to x1. */
function rod(r0: number, r1: number, x0: number, x1: number, segs: number) {
  const g = new CylinderGeometry(r1, r0, x1 - x0, segs);
  g.rotateZ(-Math.PI / 2);
  g.translate((x0 + x1) / 2, 0, 0);
  return g;
}

/** A cylinder lying along z (a joint axle), centred at (x, y). */
function axle(r: number, len: number, segs: number) {
  const g = new CylinderGeometry(r, r, len, segs);
  g.rotateX(Math.PI / 2);
  return g;
}

function roundRect(shape: Shape, w: number, h: number, r: number, hole = false) {
  const x = -w / 2;
  const y = -h / 2;
  const s = shape;
  if (!hole) {
    s.moveTo(x + r, y);
    s.lineTo(x + w - r, y);
    s.quadraticCurveTo(x + w, y, x + w, y + r);
    s.lineTo(x + w, y + h - r);
    s.quadraticCurveTo(x + w, y + h, x + w - r, y + h);
    s.lineTo(x + r, y + h);
    s.quadraticCurveTo(x, y + h, x, y + h - r);
    s.lineTo(x, y + r);
    s.quadraticCurveTo(x, y, x + r, y);
  } else {
    s.moveTo(x + r, y);
    s.quadraticCurveTo(x, y, x, y + r);
    s.lineTo(x, y + h - r);
    s.quadraticCurveTo(x, y + h, x + r, y + h);
    s.lineTo(x + w - r, y + h);
    s.quadraticCurveTo(x + w, y + h, x + w, y + h - r);
    s.lineTo(x + w, y + r);
    s.quadraticCurveTo(x + w, y, x + w - r, y);
    s.lineTo(x + r, y);
  }
  return s;
}

/**
 * Wordmark and unit number, printed small on both flanks. Each line of text costs a font
 * lookup the first time, so it yields between them.
 */
function* decalTexture(): Generator<void, CanvasTexture | null, undefined> {
  if (typeof document === "undefined") return null;
  const canvas = document.createElement("canvas");
  canvas.width = 1024;
  canvas.height = 128;
  const g = canvas.getContext("2d");
  if (!g) return null;
  g.clearRect(0, 0, canvas.width, canvas.height);
  g.textBaseline = "middle";
  g.fillStyle = "#2a2d32";
  g.font = "700 64px 'Helvetica Neue', Inter, Arial, sans-serif";
  g.letterSpacing = "8px";
  g.fillText("RANGEHAND", 14, 66);
  const w = g.measureText("RANGEHAND").width + 14;
  yield;
  g.fillStyle = "#4a4e55";
  g.beginPath();
  g.arc(w + 34, 64, 7, 0, Math.PI * 2);
  g.fill();
  g.font = "500 54px 'Helvetica Neue', Inter, Arial, sans-serif";
  g.letterSpacing = "4px";
  g.fillText("RH-07", w + 64, 68);
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  texture.anisotropy = 8;
  return texture;
}

// ---------------------------------------------------------------------------------------------
// Legs: one set of segment shapes, shared by all six (each segment's frame has x along it).

interface LegParts {
  coxa: Group;
  femur: Group;
  tibia: Group;
  foot: Group;
}

function legParts(d: Detail, mats: Mats, shadows: boolean, low: boolean): LegParts {
  const seg = d.seg;
  // Coxa: the yaw servo at the hip and its bracket out to the femur joint.
  const coxa = new Parts()
    .add("metal", new CylinderGeometry(0.02, 0.02, 0.058, seg), 0, 0, 0)
    .add("graphite", rbox(d, 0.075, 0.042, 0.044, 0.012, true), HEX.coxa / 2, 0, 0);
  // Femur: a bone shell, deeper at the hip, arched a little over the top.
  const femur = new Parts()
    .add("graphite", axle(0.025, 0.052, seg), 0, 0, 0)
    .add("metal", axle(0.013, 0.058, seg), 0, 0, 0)
    .add(
      "paint",
      profile(
        [
          [0.005, -0.021],
          [0.09, -0.019],
          [0.172, -0.013],
          [0.176, 0.012],
          [0.1, 0.026],
          [0.02, 0.026],
        ],
        0.036,
        0.007,
        d.bevel,
      ),
    )
    .add("graphite", axle(0.021, 0.046, seg), HEX.femur, 0, 0)
    .add("metal", axle(0.011, 0.052, seg), HEX.femur, 0, 0);
  // Tibia: the knee servo, a tapered brushed tube, an ankle collar.
  const tibia = new Parts()
    .add("graphite", rbox(d, 0.07, 0.04, 0.034, 0.011, true), 0.03, 0, 0)
    .add(
      "paint",
      profile(
        [
          [0.055, -0.014],
          [0.12, -0.011],
          [0.12, 0.011],
          [0.055, 0.017],
        ],
        0.03,
        0.005,
        1,
      ),
    )
    .add("metal", rod(0.0115, 0.0075, 0.05, HEX.tibia - 0.012, low ? 6 : 10))
    .add("graphite", rod(0.011, 0.011, HEX.tibia - 0.022, HEX.tibia - 0.004, low ? 6 : 10));
  // Foot: a rubber pad, levelled each frame.
  const pad = new SphereGeometry(0.021, low ? 8 : 12, low ? 5 : 8);
  pad.scale(1, 0.78, 1);
  const foot = new Parts()
    .add("rubber", pad)
    .add("graphite", new CylinderGeometry(0.012, 0.017, 0.012, low ? 6 : 10), 0, 0.012, 0);
  const into = (p: Parts) => p.into(new Group(), mats, shadows) as Group;
  return { coxa: into(coxa), femur: into(femur), tibia: into(tibia), foot: into(foot) };
}

interface LegRig {
  hip: Vector3;
  coxa: Group;
  femur: Group;
  tibia: Group;
  foot: Group;
}

// ---------------------------------------------------------------------------------------------

export function buildRover(tier: Tier): Rover {
  const steps = roverSteps(tier);
  for (;;) {
    const step = steps.next();
    if (step.done) return step.value;
  }
}

/** buildRover, a section at a time: the page stays responsive while the rover is modelled. */
export async function buildRoverSliced(tier: Tier, slicer: Slicer): Promise<Rover> {
  const steps = roverSteps(tier);
  for (;;) {
    const step = steps.next();
    if (step.done) return step.value;
    await slicer.step();
  }
}

/** The rover's construction; it pauses (yields) between sections. */
function* roverSteps(tier: Tier): Generator<void, Rover, undefined> {
  const low = tier === "low";
  const d: Detail = low
    ? { seg: 8, box: 0, bevel: 1 }
    : tier === "mid"
      ? { seg: 12, box: 2, bevel: 2 }
      : { seg: 16, box: 2, bevel: 2 };
  const shadows = true;
  const mats = makeMaterials();

  const object = new Group();
  object.name = "rover";
  const body = new Group();
  body.name = "body";
  body.rotation.order = "YZX";
  object.add(body);

  // --- Body ----------------------------------------------------------------------------------
  const shell = new Parts();
  const L = HEX.length / 2;
  // Graphite belly and core; the bone shell sits on it in two panels, split by a panel line.
  shell.add(
    "graphite",
    profile(
      [
        [-L + 0.012, -0.05],
        [L - 0.04, -0.05],
        [L - 0.004, -0.018],
        [L - 0.004, 0.004],
        [-L + 0.004, 0.004],
        [-L + 0.004, -0.03],
      ],
      HEX.width - 0.03,
      0.01,
      d.bevel,
    ),
  );
  shell.add("graphite", rbox(d, HEX.length - 0.04, 0.04, HEX.width - 0.02, 0.01), 0, 0.022, 0);
  const split = 0.11;
  shell.add(
    "paint",
    profile(
      [
        [split + 0.005, -0.003],
        [L, -0.003],
        [L - 0.004, 0.024],
        [L - 0.036, DECK],
        [split + 0.005, DECK],
      ],
      HEX.width,
      0.014,
      d.bevel,
    ),
  );
  shell.add(
    "paint",
    profile(
      [
        [-L, -0.003],
        [split - 0.005, -0.003],
        [split - 0.005, DECK],
        [-L + 0.03, DECK],
        [-L, 0.03],
      ],
      HEX.width,
      0.014,
      d.bevel,
    ),
  );
  // Hip servo housings, low on the flanks.
  for (const [x, , z] of HEX.hips) {
    shell.add("graphite", rbox(d, 0.078, 0.05, 0.05, 0.014, true), x, -0.024, z * 0.93);
  }
  // Nose: sensor bar, two lamps and the depth camera's window.
  shell.add("graphite", rbox(d, 0.016, 0.03, 0.2, 0.007), L + 0.002, 0.004, 0);
  for (const z of [-0.075, 0.075])
    shell.add("lamp", rbox(d, 0.006, 0.011, 0.04, 0.003), L + 0.01, 0.004, z);
  shell.add("glass", rbox(d, 0.006, 0.016, 0.05, 0.004), L + 0.01, 0.004, 0);
  // Rear: status light and the charge port.
  shell.add("led", new SphereGeometry(0.006, 8, 6), -L - 0.002, 0.02, -0.1);
  shell.add("graphite", rbox(d, 0.01, 0.024, 0.05, 0.005), -L - 0.002, 0.012, 0.03);
  // Belly skid.
  shell.add("dark", rbox(d, 0.32, 0.01, 0.12, 0.004), 0, -0.054, 0);

  yield;
  // Collection tray on the rear deck: bone walls over a graphite base band, a graphite rim, a
  // dark floor so the inside reads as a well.
  const wallH = BIN.rim - BIN.floor - 0.008;
  const ringOf = (w: number, long: number, r: number, wall: number, height: number) => {
    const shape = roundRect(new Shape(), w, long, r);
    shape.holes.push(
      roundRect(new Shape(), w - wall * 2, long - wall * 2, Math.max(r - wall, 0.008), true),
    );
    const g = new ExtrudeGeometry(shape, {
      depth: height,
      bevelEnabled: true,
      bevelThickness: 0.003,
      bevelSize: 0.003,
      bevelOffset: -0.003,
      bevelSegments: 1,
      curveSegments: low ? 1 : 3,
    });
    g.rotateX(-Math.PI / 2);
    return g;
  };
  shell.add("paint", ringOf(BIN.w, BIN.d, 0.03, 0.012, wallH), BIN.x, BIN.floor, 0);
  shell.add(
    "graphite",
    ringOf(BIN.w + 0.008, BIN.d + 0.008, 0.033, 0.008, 0.03),
    BIN.x,
    BIN.floor - 0.002,
    0,
  );
  shell.add(
    "graphite",
    ringOf(BIN.w + 0.012, BIN.d + 0.012, 0.035, 0.02, 0.014),
    BIN.x,
    BIN.rim - 0.014,
    0,
  );
  shell.add("dark", rbox(d, BIN.w - 0.03, 0.006, BIN.d - 0.03, 0.003), BIN.x, BIN.floor + 0.003, 0);
  if (!low) {
    const slot = rbox(d, 0.014, wallH - 0.036, 0.004, 0.006, true);
    for (const z of [-0.06, 0, 0.06]) {
      for (const x of [-1, 1]) {
        shell.add(
          "rubber",
          slot,
          BIN.x + x * (BIN.w / 2 + 0.0005),
          BIN.floor + 0.028 + (wallH - 0.036) / 2,
          z,
          0,
          Math.PI / 2,
          0,
        );
      }
    }
  }

  // Mast: base, post and a cable alongside.
  shell.add("graphite", rbox(d, 0.05, 0.03, 0.05, 0.01), MAST.x, DECK + 0.015, MAST.z);
  shell.add(
    "metal",
    new CylinderGeometry(0.012, 0.015, MAST.head - DECK - 0.02, d.seg),
    MAST.x,
    (MAST.head + DECK) / 2,
    MAST.z,
  );
  shell.add(
    "rubber",
    new CylinderGeometry(0.0035, 0.0035, MAST.head - DECK - 0.08, 5),
    MAST.x - 0.014,
    (MAST.head + DECK) / 2 - 0.02,
    MAST.z + 0.006,
  );
  // GNSS puck on the rear-left corner.
  shell.add("graphite", new CylinderGeometry(0.026, 0.03, 0.014, d.seg), -0.22, DECK + 0.007, -0.1);
  shell.add("paint", new CylinderGeometry(0.023, 0.026, 0.005, d.seg), -0.22, DECK + 0.016, -0.1);
  shell.into(body, mats, shadows);
  yield;

  const decal = yield* decalTexture();
  if (decal) {
    const decalMat = new MeshStandardMaterial({
      map: decal,
      transparent: true,
      roughness: 0.42,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      depthWrite: false,
    });
    const geo = new PlaneGeometry(0.17, 0.0213);
    for (const side of [-1, 1]) {
      const plate = new Mesh(geo, decalMat);
      plate.position.set(-0.12 * side, 0.027, side * (HEX.width / 2 + 0.0004));
      plate.rotation.y = side > 0 ? 0 : Math.PI;
      plate.name = "decal";
      body.add(plate);
    }
  }

  yield;

  // --- Legs ----------------------------------------------------------------------------------
  const parts = legParts(d, mats, shadows, low);
  const legs: LegRig[] = HEX.hips.map(([x, y, z], i) => {
    const coxa = parts.coxa.clone();
    coxa.position.set(x, y, z);
    coxa.name = `coxa-${i}`;
    const femur = parts.femur.clone();
    femur.position.set(HEX.coxa, 0, 0);
    coxa.add(femur);
    const tibia = parts.tibia.clone();
    tibia.position.set(HEX.femur, 0, 0);
    femur.add(tibia);
    const foot = parts.foot.clone();
    foot.position.set(HEX.tibia, 0, 0);
    foot.name = `foot-${i}`;
    tibia.add(foot);
    body.add(coxa);
    return { hip: new Vector3(x, y, z), coxa, femur, tibia, foot };
  });

  // Contact shade: the stage darkens what lies under the body's centre (atmosphere.ts), and a
  // small soft disc on the ground under each planted foot. The discs are placed in world space
  // (their matrix undoes the rover's own), drape on the slope, and shrink as a foot lifts.
  const occluder = new Object3D();
  occluder.name = CONTACT_OCCLUDER;
  body.add(occluder);
  const footShade = new InstancedMesh(
    contactDisc(2, 12, 0.5),
    new MeshBasicMaterial({
      name: "lab-foot-contact",
      color: 0x000000,
      vertexColors: true,
      transparent: true,
      depthWrite: false,
      side: DoubleSide,
      forceSinglePass: true,
      polygonOffset: true,
      polygonOffsetFactor: -2,
      polygonOffsetUnits: -4,
    }),
    6,
  );
  footShade.name = "foot-contact";
  footShade.matrixAutoUpdate = false;
  footShade.frustumCulled = false;
  footShade.renderOrder = 1;
  object.add(footShade);

  yield;

  // --- Arm (FA-2, simplified) ----------------------------------------------------------------
  const turret = new Group();
  turret.name = "turret";
  turret.position.set(TURRET_AHEAD, DECK, 0);
  body.add(turret);
  new Parts()
    .add("dark", new CylinderGeometry(0.052, 0.056, 0.014, Math.round(d.seg * 1.5)), 0, 0.004, 0)
    .into(turret, mats, shadows);
  const yawNode = new Group();
  turret.add(yawNode);
  const S = ARM.SHOULDER;
  new Parts()
    // The turret: a closed printed box on its pedestal, the shoulder between two cheeks.
    .add("paint", rbox(d, 0.085, S - 0.02, 0.074, 0.016, true), -0.008, (S - 0.02) / 2 + 0.01, 0)
    .add("graphite", rbox(d, 0.09, 0.012, 0.078, 0.005), -0.008, 0.016, 0)
    .add("graphite", rbox(d, 0.07, 0.07, 0.012, 0.01, true), 0, S - 0.004, 0.044)
    .add("graphite", rbox(d, 0.07, 0.07, 0.012, 0.01, true), 0, S - 0.004, -0.044)
    .add("metal", axle(0.016, 0.104, d.seg), 0, S, 0)
    // The two QDD drives hanging below and in front of the shoulder axis.
    .add("dark", axle(0.03, 0.03, d.seg), 0.042, S - 0.06, 0.058)
    .add("dark", axle(0.026, 0.028, d.seg), 0.042, S - 0.06, -0.058)
    .into(yawNode, mats, shadows);
  // The parallelogram's crank at the shoulder, and its rod parallel to the upper arm.
  const C = 0.05;
  const crank = new Group();
  crank.position.set(0, S, -0.056);
  yawNode.add(crank);
  new Parts()
    .add("graphite", rbox(d, C + 0.02, 0.016, 0.01, 0.005), C / 2, 0, 0)
    .into(crank, mats, shadows);
  const linkRod = new Group();
  yawNode.add(linkRod);
  new Parts()
    .add("graphite", rod(0.0055, 0.0055, 0, ARM.L1, low ? 5 : 8), 0, 0, 0)
    .into(linkRod, mats, shadows);
  const shoulder = new Group();
  shoulder.position.set(0, S, 0);
  yawNode.add(shoulder);
  new Parts()
    .add("paint", axle(0.034, 0.064, d.seg + 4), 0, 0, 0)
    .add("metal", rod(0.0155, 0.0155, 0.02, ARM.L1 - 0.02, d.seg), 0, 0, 0)
    .add(
      "paint",
      profile(
        [
          [0.02, -0.022],
          [0.11, -0.017],
          [0.11, 0.017],
          [0.02, 0.022],
        ],
        0.05,
        0.008,
        d.bevel,
      ),
      0,
      0,
      0,
    )
    .add("graphite", axle(0.024, 0.05, d.seg), ARM.L1, 0, 0)
    .add("metal", axle(0.012, 0.072, d.seg), ARM.L1, 0, 0)
    .into(shoulder, mats, shadows);
  const elbow = new Group();
  elbow.position.set(ARM.L1, 0, 0);
  shoulder.add(elbow);
  new Parts()
    .add("metal", rod(0.0135, 0.012, 0.0, ARM.L2 - 0.05, d.seg), 0, 0, 0)
    .add("graphite", rbox(d, C + 0.024, 0.016, 0.01, 0.005), -C / 2, 0, -0.056)
    .add("graphite", rbox(d, 0.012, 0.02, 0.06, 0.004), -0.004, 0, -0.03)
    // Forearm-roll servo, sealed pod.
    .add("graphite", rbox(d, 0.06, 0.036, 0.036, 0.01, true), ARM.L2 - 0.04, 0, 0)
    .into(elbow, mats, shadows);
  const wrist = new Group();
  wrist.position.set(ARM.L2, 0, 0);
  elbow.add(wrist);
  new Parts()
    // Wrist pitch servo, tool flange and the gripper's palm.
    .add("graphite", rbox(d, 0.036, 0.05, 0.04, 0.01, true), 0, -0.01, 0)
    .add("metal", new CylinderGeometry(0.019, 0.019, 0.012, d.seg), 0, -0.042, 0)
    .add("paint", rbox(d, 0.036, 0.034, 0.064, 0.01, true), 0, -0.066, 0)
    .add("glass", axle(0.007, 0.006, d.seg), 0.019, -0.06, 0, 0, Math.PI / 2, 0)
    .into(wrist, mats, shadows);
  const fingers: Group[] = [];
  for (const side of [-1, 1]) {
    const finger = new Group();
    new Parts()
      .add("graphite", rbox(d, 0.022, 0.08, 0.01, 0.004), 0, -0.118, 0)
      .add("rubber", rbox(d, 0.018, 0.036, 0.004, 0.0015), 0, -0.135, -side * 0.006)
      .into(finger, mats, shadows);
    wrist.add(finger);
    fingers.push(finger);
  }
  const grasp = new Group();
  grasp.name = "grasp";
  grasp.position.set(0, -ARM.GRASP, 0);
  wrist.add(grasp);

  yield;

  // --- Mast head -----------------------------------------------------------------------------
  const pan = new Group();
  pan.position.set(MAST.x, MAST.head, MAST.z);
  body.add(pan);
  const tilt = new Group();
  pan.add(tilt);
  const head = new Parts()
    .add("paint", rbox(d, 0.05, 0.042, 0.12, 0.014, true), 0, 0, 0)
    .add("graphite", rbox(d, 0.008, 0.034, 0.11, 0.006), 0.024, 0, 0)
    .add("graphite", new CylinderGeometry(0.02, 0.022, 0.016, d.seg), 0, 0.029, 0)
    .add("glass", new CylinderGeometry(0.019, 0.019, 0.01, d.seg), 0, 0.041, 0)
    .add("graphite", new CylinderGeometry(0.017, 0.019, 0.006, d.seg), 0, 0.049, 0);
  for (const z of [-0.036, 0.036]) {
    head.add("dark", axle(0.013, 0.014, d.seg), 0.03, 0, z, 0, Math.PI / 2, 0);
    head.add("glass", axle(0.009, 0.006, d.seg), 0.037, 0, z, 0, Math.PI / 2, 0);
  }
  head.into(tilt, mats, shadows);
  const eye = new Group();
  eye.name = "eye";
  eye.position.set(0.04, 0, 0);
  tilt.add(eye);

  yield;

  // --- Tray contents: cut broom piling up ---------------------------------------------------
  const heap = new Group();
  heap.position.set(BIN.x, BIN.floor + 0.012, 0);
  body.add(heap);
  const clumpGeo = new IcosahedronGeometry(0.03, 0);
  const leaf = new MeshStandardMaterial({ color: "#4f6a2a", roughness: 0.85, flatShading: true });
  const bloom = new MeshStandardMaterial({ color: "#c9a826", roughness: 0.8, flatShading: true });
  const clumps: Mesh[] = [];
  for (let i = 0; i < 8; i++) {
    const c = new Mesh(clumpGeo, i % 3 === 2 ? bloom : leaf);
    const a = i * 2.4;
    const r = 0.02 + (i % 4) * 0.022;
    c.position.set(Math.cos(a) * r, 0.012 + Math.floor(i / 4) * 0.022, Math.sin(a) * r * 1.2);
    c.scale.set(1.3 + (i % 3) * 0.3, 0.55, 1 + (i % 2) * 0.4);
    c.rotation.set(i, i * 0.7, 0);
    c.castShadow = shadows;
    c.visible = false;
    heap.add(c);
    clumps.push(c);
  }

  yield;

  // --- Motion --------------------------------------------------------------------------------
  const jw = 13;
  const joint = {
    yaw: new Spring(jw, 0.82),
    shoulder: new Spring(jw, 0.72),
    bend: new Spring(jw * 1.15, 0.7),
    grip: new Spring(24, 0.9),
  };
  const headS = { pan: new Spring(6, 0.8), tilt: new Spring(6, 0.8) };
  const springs = [...Object.values(joint), ...Object.values(headS)];

  // Arm waypoints as the grasp point in turret cylinder coordinates (yaw, radius, height):
  // moves between them run along arcs in that space, which reads as a deliberate swing.
  interface Way {
    yaw: number;
    r: number;
    h: number;
  }
  // Ready: cocked forward and low like a mantis, the gripper hanging just ahead of the nose,
  // under the mast camera's line of sight.
  const REST: Way = { yaw: 0, r: 0.44, h: S - 0.11 - ARM.GRASP };
  // Over the tray's middle, high enough for the hanging plant to clear the rim. The arm
  // swings round the left side, away from the mast.
  const BIN_WAY: Way = {
    yaw: Math.PI,
    r: TURRET_AHEAD - BIN.x,
    h: BIN.rim + 0.12 + GRASP_HEIGHT - DECK,
  };
  const wayOf = (p: Vector3, out: Way): Way => {
    out.yaw = Math.atan2(-p.z, p.x);
    out.r = Math.hypot(p.x, p.z);
    out.h = p.y;
    return out;
  };
  const wp = new Vector3();
  /** Pose along the arc from a to b at u; `rise` lifts the middle of the path. */
  const arc = (a: Way, b: Way, u: number, rise: number, down: Vector3, out: ArmAngles) => {
    const yaw = lerp(a.yaw, b.yaw, u);
    const r = lerp(a.r, b.r, u);
    const h = lerp(a.h, b.h, u) + rise * Math.sin(Math.PI * u);
    wp.set(r * Math.cos(yaw), h, -r * Math.sin(yaw));
    return aimArm(wp, down, out, yaw);
  };

  const tmp = {
    v: new Vector3(),
    w: new Vector3(),
    down: new Vector3(),
    q: new Quaternion(),
    m: new Matrix4(),
    hover: { yaw: 0, r: 0, h: 0 },
    lifted: { yaw: 0, r: 0, h: 0 },
    bin: { ...BIN_WAY },
    pose: { yaw: 0, shoulder: 0, bend: 0 },
    leg: { yaw: 0, shoulder: 0, bend: 0 },
    plant: new Vector3(),
  };
  const gait = makeGait();
  const target = new Vector3();
  const foot = new Vector3();

  let snapNext = true;
  let lastT: number | null = null;
  // The last call's inputs, copied into fixed storage (update runs every frame: no garbage).
  const lastState: RoverState = { x: 0, z: 0, heading: 0, row: 0, pull: null, covered: 0 };
  const lastPull = { target: 0, phase: 0 };
  let lastPlan: Plan | null = null;
  let lastTime = 0;

  /** The body's pose over planted feet for this moment of a pull (all zero outside one). */
  const lean = { k: 0, dz: 0, pitch: 0, yaw: 0, shake: 0 };
  function pullPose(phase: number, t: number) {
    if (phase < 0) {
      lean.k = lean.dz = lean.pitch = lean.yaw = lean.shake = 0;
      return lean;
    }
    const inK = smooth(0, P.lean, phase);
    // Leans in over the plant, then pulls back up and out of the lean as the root lets go.
    lean.k = inK - smooth(P.strain, P.back, phase);
    lean.yaw = inK - smooth(P.up, P.back, phase);
    // Crouch to reach, a push of strain, the heave as it comes, then back to standing height,
    // with a small bounce once the load is off.
    const after = Math.max(0, phase - P.up) * PULL_SECONDS;
    lean.dz =
      -0.035 * inK +
      0.012 * smooth(P.closed, P.strain, phase) +
      0.063 * smooth(P.strain, P.up, phase) -
      0.04 * smooth(P.up + 0.02, P.back, phase) +
      0.008 * Math.sin(after * 11) * Math.exp(-after * 5) * (phase > P.up ? 1 : 0);
    // Nose down while reaching; nose up a touch as it heaves.
    lean.pitch =
      0.09 * (inK - smooth(P.strain, P.up, phase)) -
      0.035 * smooth(P.strain, P.lifted, phase) * (1 - smooth(P.up, P.bin, phase));
    // Strain: a fine tremor through the body while the root holds.
    const strain =
      smooth(P.closed + 0.02, P.strain - 0.03, phase) *
      (1 - smooth(P.strain - 0.01, P.strain + 0.03, phase));
    lean.shake = strain * Math.sin(t * 2 * Math.PI * 17) * 0.0022;
    return lean;
  }

  function update(state: RoverState, plan: Plan, t: number, dt: number): Carried | null {
    const jump = lastT === null || Math.abs(t - lastT) > 0.5 || dt < 0 || dt > 0.25;
    const snap = snapNext || jump;
    snapNext = false;
    lastT = t;
    if (state !== lastState) {
      lastState.x = state.x;
      lastState.z = state.z;
      lastState.heading = state.heading;
      lastState.row = state.row;
      lastState.covered = state.covered;
      if (state.pull) {
        lastPull.target = state.pull.target;
        lastPull.phase = state.pull.phase;
        lastState.pull = lastPull;
      } else lastState.pull = null;
    }
    lastPlan = plan;
    lastTime = t;
    const step = snap ? 0 : dt;

    const pull = state.pull;
    const phase = pull ? pull.phase : -1;
    const tgt = pull ? plan.targets[pull.target] : undefined;
    const ch = Math.cos(state.heading);
    const sh = Math.sin(state.heading);
    const ground = heightAt(state.x, state.z);
    object.position.set(state.x, ground, state.z);
    object.rotation.y = state.heading;

    // --- Gait and body ---------------------------------------------------------------------
    gaitAt(plan, t, gait);
    // Body height from the ground under the nominal stance, a little lower on a slope.
    let sum = 0;
    for (let i = 0; i < 6; i++) sum += neutralFoot(state, i, foot).y - FOOT_R;
    const g = slopeAt(state.x, state.z);
    const slope = g.length();
    let y = sum / 6 + HEX.center - 0.06 * Math.min(slope, 0.6) - ground;
    // Level, with a fifth of the slope let in so the body sits into the hill.
    const fwdSlope = g.x * ch - g.y * sh;
    const sideSlope = g.x * sh + g.y * ch;
    let pitch = Math.atan(fwdSlope) * 0.2;
    let roll = -Math.atan(sideSlope) * 0.2;
    let lx = 0;
    let lz = 0;
    let yaw = 0;
    // Walking: a weighted bob (down as the tripods hand over), sway toward the standing
    // tripod, a slight nose-down into the walk.
    const env = gait.envelope;
    const lift = Math.sin(Math.PI * gait.u);
    y += env * (-0.007 * (1 - lift));
    const sway = env * 0.008 * lift * (gait.standing === 0 ? -1 : 1);
    lz += sway;
    roll += sway * 1.1;
    pitch -= env * 0.012;
    // Stopping: a small settle, then still.
    const seg = plan.segments[segIndexAt(plan, clamp(t, 0, plan.duration))];
    if (seg?.kind === "pull") {
      const tau = clamp(t, 0, plan.duration) - seg.t0;
      const k = Math.exp(-tau * 5.5);
      y -= 0.009 * Math.sin(tau * 13) * k;
      pitch -= 0.014 * Math.sin(tau * 11) * k;
    }
    // Pulling: lean in over the plant within the body's range, the feet planted.
    if (tgt) {
      const px = (tgt.x - state.x) * ch - (tgt.z - state.z) * sh;
      const pz = (tgt.x - state.x) * sh + (tgt.z - state.z) * ch;
      const n = Math.hypot(px, pz) || 1;
      const lp = pullPose(phase, t);
      lx += (px / n) * HEX.lean * lp.k;
      lz += (pz / n) * HEX.lean * lp.k;
      yaw += clamp(Math.atan2(-pz, px - TURRET_AHEAD) * 0.5, -0.3, 0.3) * lp.yaw;
      y += lp.dz + lp.shake;
      pitch -= lp.pitch;
    }
    body.position.set(lx, y, lz);
    body.rotation.set(roll, yaw, pitch);
    // Never ask a leg for more than it has: lower the body until every planted foot is in reach.
    object.updateWorldMatrix(true, false);
    body.updateMatrix();
    tmp.m.multiplyMatrices(object.matrixWorld, body.matrix).invert();
    let drop = 0;
    for (let i = 0; i < 6; i++) {
      const leg = legs[i];
      const f = gait.feet[i];
      if (!leg || !f) continue;
      tmp.v.copy(f.pos).applyMatrix4(tmp.m).sub(leg.hip);
      const rho = Math.hypot(tmp.v.x, tmp.v.z) - HEX.coxa;
      if (rho >= REACH) continue;
      const v = Math.sqrt(REACH * REACH - rho * rho);
      drop = Math.max(drop, -tmp.v.y - v);
    }
    if (drop > 0) {
      body.position.y -= drop;
      body.updateMatrix();
      tmp.m.multiplyMatrices(object.matrixWorld, body.matrix).invert();
    }
    body.updateMatrixWorld(false);

    // Legs: coxa yaw toward the foot, then femur and tibia pitch in the leg's plane.
    for (let i = 0; i < 6; i++) {
      const leg = legs[i];
      const f = gait.feet[i];
      if (!leg || !f) continue;
      tmp.v.copy(f.pos).applyMatrix4(tmp.m).sub(leg.hip);
      const r = Math.hypot(tmp.v.x, tmp.v.z);
      leg.coxa.rotation.y = Math.atan2(-tmp.v.z, tmp.v.x);
      solveArm(r - HEX.coxa, tmp.v.y, tmp.leg, HEX.femur, HEX.tibia);
      leg.femur.rotation.z = tmp.leg.shoulder;
      leg.tibia.rotation.z = -tmp.leg.bend;
      leg.foot.rotation.z = tmp.leg.bend - tmp.leg.shoulder;
    }

    // Foot contact discs, in world space.
    footShade.matrix.copy(object.matrix).invert();
    for (let i = 0; i < 6; i++) {
      const f = gait.feet[i];
      if (!f) continue;
      const floor = heightAt(f.pos.x, f.pos.z);
      const k = 1 - smooth(0.0, 0.07, f.pos.y - FOOT_R - floor);
      const n = slopeAt(f.pos.x, f.pos.z);
      tmp.w.set(-n.x, 1, -n.y).normalize();
      tmp.q.setFromUnitVectors(Y_UP, tmp.w);
      tmp.v.set(f.pos.x, floor + 0.012, f.pos.z);
      const r = 0.075 * k;
      footShade.setMatrixAt(i, tmp.m.compose(tmp.v, tmp.q, s4.set(r, 1, r)));
    }
    footShade.instanceMatrix.needsUpdate = true;

    // Head: glance toward the plant being pulled.
    if (tgt && phase < P.bin) {
      const lxp = (tgt.x - state.x) * ch - (tgt.z - state.z) * sh - MAST.x;
      const lzp = (tgt.x - state.x) * sh + (tgt.z - state.z) * ch - MAST.z;
      headS.pan.target = clamp(Math.atan2(-lzp, lxp) * 0.6, -0.8, 0.8);
      headS.tilt.target = -0.28;
    } else {
      headS.pan.target = 0;
      headS.tilt.target = -0.1;
    }
    for (const s of Object.values(headS)) {
      if (snap) s.snap();
      else s.step(step);
    }
    pan.rotation.y = headS.pan.x;
    tilt.rotation.z = headS.tilt.x;

    object.updateWorldMatrix(false, true);
    // World down and the plant, in the turret's frame.
    turret.getWorldQuaternion(tmp.q).invert();
    const down = tmp.down.set(0, -1, 0).applyQuaternion(tmp.q);

    // --- Arm -------------------------------------------------------------------------------
    const pose = tmp.pose;
    let grip = 0.15;
    if (tgt && pull) {
      target.set(tgt.x, tgt.y + GRASP_HEIGHT, tgt.z);
      const local = turret.worldToLocal(tmp.v.copy(target));
      const hover = wayOf(local, tmp.hover);
      hover.h += 0.22;
      const lifted = wayOf(local, tmp.lifted);
      lifted.h += 0.3;
      const bin = tmp.bin;
      bin.yaw = hover.yaw > Math.PI / 2 || hover.yaw < -Math.PI / 2 ? hover.yaw : Math.PI;
      if (phase < P.hover) {
        arc(REST, hover, ease(clamp((phase - 0.02) / (P.hover - 0.02))), 0.06, down, pose);
      } else if (phase < P.grip) {
        const u = ease((phase - P.hover) / (P.grip - P.hover));
        aimArm(tmp.w.copy(local).setY(local.y + 0.22 * (1 - u)), down, pose, hover.yaw);
      } else if (phase < P.strain) {
        // Holding on: a centimetre of stretch as the strain builds, the root not giving yet.
        const u = smooth(P.closed, P.strain, phase);
        aimArm(tmp.w.copy(local).setY(local.y + 0.008 * u), down, pose, hover.yaw);
      } else if (phase < P.up) {
        // It gives: out of the ground fast, slowing as the roots clear.
        const u = 1 - (1 - clamp((phase - P.strain) / (P.up - P.strain))) ** 2.4;
        aimArm(tmp.w.copy(local).setY(local.y + 0.008 + 0.292 * u), down, pose, hover.yaw);
      } else if (phase < P.bin) {
        // The lifted point follows the body as it stands back up, then the swing to the tray.
        lifted.h = local.y + 0.3;
        arc(lifted, bin, ease((phase - P.up) / (P.bin - P.up)), 0.08, down, pose);
      } else if (phase < P.back) {
        arc(bin, bin, 0, 0, down, pose);
      } else {
        arc(bin, REST, ease((phase - P.back) / (1 - P.back)), 0.08, down, pose);
      }
      const closing = smooth(P.grip, P.closed - 0.01, phase);
      const opening = smooth(P.release, P.open, phase);
      grip = phase < P.grip ? lerp(0.15, 0, smooth(0, P.hover, phase)) : closing * (1 - opening);
    } else {
      arc(REST, REST, 0, 0, down, pose);
    }
    joint.yaw.target = pose.yaw;
    joint.shoulder.target = pose.shoulder;
    joint.bend.target = pose.bend;
    joint.grip.target = grip;
    for (const s of Object.values(joint)) {
      if (snap) s.snap();
      else s.step(step);
    }
    // The strain's tremor reaches the arm too.
    const shake = tgt ? lean.shake * 2.5 : 0;
    yawNode.rotation.y = joint.yaw.x;
    shoulder.rotation.z = joint.shoulder.x + shake;
    elbow.rotation.z = -joint.bend.x;
    const forearm = joint.shoulder.x - joint.bend.x;
    crank.rotation.z = forearm + Math.PI;
    linkRod.position.set(
      Math.cos(forearm + Math.PI) * C,
      S + Math.sin(forearm + Math.PI) * C,
      -0.056,
    );
    linkRod.rotation.z = joint.shoulder.x + shake;
    // The wrist levels the gripper: in-plane angle of world down, minus the chain above it.
    wrist.rotation.z =
      downAngle(down, joint.yaw.x) + Math.PI / 2 - joint.shoulder.x + joint.bend.x - shake;
    const gr = clamp(joint.grip.x, -0.05, 1.05);
    const half = lerp(0.034, 0.011, gr);
    for (let i = 0; i < fingers.length; i++) {
      const f = fingers[i];
      if (f) f.position.z = (i === 0 ? -1 : 1) * half;
    }

    // Status light breathes.
    (mats.led as MeshStandardMaterial).emissiveIntensity = 1.4 + 0.8 * Math.sin(t * 2.6) ** 2;

    // Cut broom in the tray.
    const inBin = pulledBy(plan, t - PULL_SECONDS * (P.release - PULLED_AT) - 0.3);
    for (let i = 0; i < clumps.length; i++) {
      const c = clumps[i];
      if (c) c.visible = i < inBin;
    }

    object.updateWorldMatrix(false, true);
    return carried(pull, plan, phase);
  }

  const out: Carried = { target: 0, root: new Vector3(), scale: 1, lean: 0 };
  function carried(pull: RoverState["pull"], plan: Plan, phase: number): Carried | null {
    if (!pull) return null;
    const tgt = plan.targets[pull.target];
    if (!tgt || phase < P.closed) return null;
    out.target = pull.target;
    out.scale = tgt.scale;
    grasp.getWorldPosition(out.root);
    out.root.y -= GRASP_HEIGHT;
    // Held at the base, the plant only starts to move once the root gives.
    if (phase < P.strain) {
      out.root.y = Math.max(out.root.y, tgt.y - 0.04);
      out.lean = 0.02 * Math.sin((phase - P.closed) * PULL_SECONDS * 9);
      return out;
    }
    const tau = (phase - P.strain) * PULL_SECONDS;
    // The jolt as it comes free, then the swing's lag and lead, then a decaying pendulum.
    let sway = 0.16 * Math.sin(tau * 10) * Math.exp(-tau * 3);
    if (phase >= P.up) {
      const s = clamp((phase - P.up) / (P.bin - P.up));
      sway += -0.3 * Math.sin(2 * Math.PI * s) * (1 - 0.4 * s);
      const after = Math.max(0, phase - P.bin) * PULL_SECONDS;
      sway += 0.12 * Math.sin(after * 9) * Math.exp(-after * 3) * (phase >= P.bin ? 1 : 0);
    }
    if (phase >= P.release) {
      const fall = (phase - P.release) * PULL_SECONDS;
      out.root.y -= 4.9 * fall * fall;
      sway += fall * 6;
      body.localToWorld(tmp.v.set(BIN.x, BIN.floor, 0));
      if (out.root.y < tmp.v.y + 0.02) return null;
    }
    out.lean = sway;
    return out;
  }

  function settle() {
    snapNext = true;
    if (lastPlan) update(lastState, lastPlan, lastTime, 0);
    for (const s of springs) s.snap();
  }

  return { object, eye, update, settle };
}

/** Triangles drawn for an object tree (for budgets and the harness). */
export function triangleCount(root: Object3D): number {
  let n = 0;
  root.traverse((o) => {
    if (!(o instanceof Mesh) || !o.visible) return;
    const g = o.geometry as BufferGeometry;
    n += (g.index ? g.index.count : (g.attributes.position?.count ?? 0)) / 3;
  });
  return Math.round(n);
}
