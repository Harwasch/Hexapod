import {
  BoxGeometry,
  type BufferGeometry,
  CanvasTexture,
  Color,
  CylinderGeometry,
  ExtrudeGeometry,
  Group,
  LatheGeometry,
  type Material,
  Matrix4,
  Mesh,
  MeshPhysicalMaterial,
  MeshStandardMaterial,
  type Object3D,
  PlaneGeometry,
  Quaternion,
  Shape,
  SphereGeometry,
  SRGBColorSpace,
  Vector2,
  Vector3,
  Euler,
  IcosahedronGeometry,
} from "three";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";

import type { Carried, Rover, Tier } from "./contracts";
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
  segmentAt,
  TURRET_AHEAD,
} from "./plan";
import { heightAt } from "./terrain";

/*
 * Rangehand RH-07, modelled in code. Body frame: x forward, y up, z to the right, origin on
 * the ground under the centre. 1.36 m long, 1.08 m across the tyres.
 */

export const WHEEL_R = 0.2;
const WHEELBASE = 0.96;
const TRACK = 0.94;
const DECK_Y = 0.585;
/** The arm: upper arm and forearm lengths, shoulder axis above the turret ring, wrist to grasp. */
export const ARM = { L1: 0.62, L2: 0.9, SHOULDER: 0.175, GRASP: 0.2 } as const;
/** The gripper closes on the stem this far above the root. */
export const GRASP_HEIGHT = 0.12;
const BIN = { x: -0.37, floor: 0.49, rim: 0.8 } as const;
const MAST = { x: -0.655, head: 1.3 } as const;

/** Phase marks inside one pull (fractions of PULL_SECONDS). */
const P = {
  hover: 0.2,
  grip: 0.36,
  closed: 0.44,
  lifted: PULLED_AT,
  bin: 0.76,
  release: 0.77,
  open: 0.82,
  back: 0.84,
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
 * Two-link planar IK in the arm's vertical plane, elbow up. `r` is the wrist's distance out
 * along the plane from the shoulder axis, `h` its height above it. Points beyond the reach are
 * pulled onto its edge, so the result is always finite.
 */
export function solveArm(r: number, h: number, out: ArmAngles, L1 = ARM.L1, L2 = ARM.L2) {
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
 * turret ring) with the gripper hanging along `down` (world down in the same frame), as close
 * to vertical as the arm's plane allows.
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

type MatKey =
  "paint" | "graphite" | "rubber" | "metal" | "dark" | "glass" | "pink" | "lamp" | "led";
type Mats = Record<MatKey, Material>;

function makeMaterials(): Mats {
  return {
    paint: new MeshPhysicalMaterial({
      color: new Color("#ddd6c6"),
      roughness: 0.38,
      metalness: 0,
      clearcoat: 1,
      clearcoatRoughness: 0.1,
    }),
    graphite: new MeshStandardMaterial({ color: "#33373d", roughness: 0.52, metalness: 0.3 }),
    rubber: new MeshStandardMaterial({ color: "#1d1d1f", roughness: 0.93, metalness: 0 }),
    metal: new MeshStandardMaterial({ color: "#c4c7cb", roughness: 0.28, metalness: 1 }),
    dark: new MeshStandardMaterial({ color: "#4a4e55", roughness: 0.35, metalness: 0.85 }),
    glass: new MeshPhysicalMaterial({
      color: "#05070a",
      roughness: 0.04,
      metalness: 0.1,
      clearcoat: 1,
      clearcoatRoughness: 0.02,
    }),
    pink: new MeshStandardMaterial({ color: "#ff3d8b", roughness: 0.6 }),
    lamp: new MeshStandardMaterial({
      color: "#fff4e2",
      emissive: "#fff1dc",
      emissiveIntensity: 1.6,
      roughness: 0.2,
    }),
    led: new MeshStandardMaterial({
      color: "#ff3d8b",
      emissive: "#ff3d8b",
      emissiveIntensity: 2.2,
      roughness: 0.3,
    }),
  };
}

const m4 = new Matrix4();
const q4 = new Quaternion();
const e4 = new Euler();
const s4 = new Vector3();
const p4 = new Vector3();
const UP = new Vector3(0, 1, 0);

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
  lugs: number;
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
  g.font = "700 70px 'Helvetica Neue', Inter, Arial, sans-serif";
  g.letterSpacing = "9px";
  g.fillText("RANGEHAND", 18, 66);
  const w = g.measureText("RANGEHAND").width + 18;
  yield;
  g.fillStyle = "#ff3d8b";
  g.fillRect(w + 30, 40, 10, 50);
  g.fillStyle = "#4a4e55";
  g.font = "500 54px 'Helvetica Neue', Inter, Arial, sans-serif";
  g.letterSpacing = "4px";
  g.fillText("RH-07", w + 62, 68);
  const texture = new CanvasTexture(canvas);
  texture.colorSpace = SRGBColorSpace;
  texture.anisotropy = 8;
  return texture;
}

// ---------------------------------------------------------------------------------------------
// Parts of the robot

function wheel(d: Detail, mats: Mats, shadows: boolean): Group {
  const parts = new Parts();
  const R = WHEEL_R;
  const tyre = new LatheGeometry(
    [
      [0.118, -0.068],
      [0.158, -0.071],
      [0.183, -0.067],
      [0.196, -0.056],
      [R - 0.002, -0.04],
      [R, 0],
      [R - 0.002, 0.04],
      [0.196, 0.056],
      [0.183, 0.067],
      [0.158, 0.071],
      [0.118, 0.068],
    ].map(([x, y]) => new Vector2(x, y)),
    Math.round(d.seg * 1.5),
  );
  tyre.rotateX(Math.PI / 2);
  parts.add("rubber", tyre);
  // Chevron lugs, staggered across the two halves of the tread.
  const lug = new BoxGeometry(0.026, 0.034, 0.064);
  const n = d.lugs;
  const mm = new Matrix4();
  const rz = new Matrix4();
  const rx = new Matrix4();
  for (let i = 0; i < n; i++) {
    for (const side of [-1, 1]) {
      const a = ((i + (side > 0 ? 0.5 : 0)) / n) * Math.PI * 2;
      rz.makeRotationZ(a);
      rx.makeRotationX(side * 0.42);
      mm.makeTranslation(R - 0.001, 0, side * 0.034);
      mm.premultiply(rz);
      mm.multiply(rx);
      parts.addM("rubber", lug, mm);
    }
  }
  const rim = new LatheGeometry(
    [
      [0.126, -0.058],
      [0.126, 0.05],
      [0.118, 0.056],
      [0.1, 0.05],
      [0.07, 0.036],
      [0.05, 0.04],
      [0.001, 0.042],
    ].map(([x, y]) => new Vector2(x, y)),
    d.seg + 4,
  );
  rim.rotateX(Math.PI / 2);
  parts.add("dark", rim);
  const cap = new CylinderGeometry(0.034, 0.04, 0.03, d.seg);
  parts.add("metal", cap, 0, 0, 0.054, Math.PI / 2);
  if (d.lugs > 12) {
    const bolt = new CylinderGeometry(0.007, 0.007, 0.012, 6);
    for (let i = 0; i < 5; i++) {
      const a = (i / 5) * Math.PI * 2;
      parts.add("metal", bolt, Math.cos(a) * 0.058, Math.sin(a) * 0.058, 0.045, Math.PI / 2);
    }
  }
  return parts.into(new Group(), mats, shadows) as Group;
}

interface WheelRig {
  /** Body-frame hub position at rest. */
  x: number;
  z: number;
  sus: Group;
  spin: Group;
  arm: Group;
  armLength: number;
  damper: Mesh | null;
  offset: Spring;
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
    ? { seg: 10, box: 0, bevel: 1, lugs: 10 }
    : tier === "mid"
      ? { seg: 14, box: 2, bevel: 2, lugs: 12 }
      : { seg: 16, box: 2, bevel: 2, lugs: 14 };
  const shadows = true;
  const mats = makeMaterials();

  const object = new Group();
  object.name = "rover";
  const body = new Group();
  body.name = "body";
  body.rotation.order = "ZXY";
  object.add(body);

  // --- Chassis -------------------------------------------------------------------------------
  const chassis = new Parts();
  // Lower tub: graphite, with a raked skid at the front.
  chassis.add(
    "graphite",
    profile(
      [
        [-0.66, 0.27],
        [-0.6, 0.2],
        [0.48, 0.2],
        [0.62, 0.3],
        [0.62, 0.365],
        [-0.66, 0.365],
      ],
      0.64,
      0.025,
      d.bevel,
    ),
  );
  // Painted shell in three panels; the gaps between them are the panel lines.
  chassis.add(
    "paint",
    profile(
      [
        [0.172, 0.35],
        [0.61, 0.35],
        [0.655, 0.45],
        [0.62, 0.56],
        [0.172, 0.56],
      ],
      0.68,
      0.02,
      d.bevel,
    ),
  );
  chassis.add(
    "paint",
    profile(
      [
        [-0.13, 0.35],
        [0.158, 0.35],
        [0.158, 0.555],
        [-0.13, 0.555],
      ],
      0.68,
      0.02,
      d.bevel,
    ),
  );
  chassis.add(
    "paint",
    profile(
      [
        [-0.685, 0.35],
        [-0.144, 0.35],
        [-0.144, 0.49],
        [-0.67, 0.49],
        [-0.685, 0.47],
      ],
      0.68,
      0.016,
      d.bevel,
    ),
  );
  // Recessed graphite strip along the top of the mid panel (a service hatch).
  chassis.add("graphite", rbox(d, 0.2, 0.01, 0.42, 0.004), 0.014, 0.556, 0);
  // Front bumper and light bar.
  chassis.add("graphite", rbox(d, 0.06, 0.06, 0.56, 0.025, true), 0.6, 0.235, 0);
  chassis.add("graphite", rbox(d, 0.02, 0.04, 0.5, 0.01), 0.624, 0.33, 0);
  for (const z of [-0.18, 0.18])
    chassis.add("lamp", rbox(d, 0.012, 0.018, 0.12, 0.006), 0.634, 0.33, z);
  // Rear bumper.
  chassis.add("graphite", rbox(d, 0.05, 0.06, 0.58, 0.02), -0.69, 0.28, 0);
  // Side rails under the shell lip, where the suspension arms hang.
  for (const z of [-1, 1]) chassis.add("dark", rbox(d, 1.02, 0.05, 0.03, 0.012), 0, 0.3, z * 0.335);

  yield;
  // Collection bin, in the body's language: bone walls over a graphite base band, a graphite
  // rim, vent slots on every face, and a dark liner so the inside reads as a well.
  const binW = 0.5;
  const binD = 0.6;
  const wallH = BIN.rim - BIN.floor - 0.012;
  /** A rounded-rectangle ring, w by long, `wall` thick, standing `height` tall. */
  const ringOf = (w: number, long: number, r: number, wall: number, height: number) => {
    const shape = roundRect(new Shape(), w, long, r);
    shape.holes.push(
      roundRect(new Shape(), w - wall * 2, long - wall * 2, Math.max(r - wall, 0.01), true),
    );
    const g = new ExtrudeGeometry(shape, {
      depth: height,
      bevelEnabled: true,
      bevelThickness: 0.005,
      bevelSize: 0.005,
      bevelOffset: -0.005,
      bevelSegments: 1,
      curveSegments: low ? 1 : 3,
    });
    g.rotateX(-Math.PI / 2);
    return g;
  };
  chassis.add("paint", ringOf(binW, binD, 0.05, 0.02, wallH), BIN.x, BIN.floor, 0);
  // Liner just inside the walls.
  chassis.add(
    "graphite",
    ringOf(binW - 0.044, binD - 0.044, 0.03, 0.008, wallH - 0.01),
    BIN.x,
    BIN.floor + 0.004,
    0,
  );
  // Base band and rim.
  chassis.add(
    "graphite",
    ringOf(binW + 0.012, binD + 0.012, 0.056, 0.012, 0.085),
    BIN.x,
    BIN.floor - 0.004,
    0,
  );
  chassis.add(
    "graphite",
    ringOf(binW + 0.018, binD + 0.018, 0.058, 0.034, 0.026),
    BIN.x,
    BIN.rim - 0.026,
    0,
  );
  chassis.add("dark", rbox(d, binW - 0.05, 0.012, binD - 0.05, 0.005), BIN.x, BIN.floor + 0.006, 0);
  // Vent slots: dark rounded cut-outs, standing a hair proud of the wall.
  if (!low) {
    const slotY = BIN.floor + 0.085 + (wallH - 0.085 - 0.03) / 2;
    const slotH = wallH - 0.085 - 0.07;
    const slot = rbox(d, 0.022, slotH, 0.006, 0.009, true);
    for (const x of [-0.165, -0.055, 0.055, 0.165]) {
      for (const z of [-1, 1])
        chassis.add("rubber", slot, BIN.x + x, slotY, z * (binD / 2 + 0.001));
    }
    for (const z of [-0.12, 0, 0.12]) {
      for (const x of [-1, 1]) {
        chassis.add("rubber", slot, BIN.x + x * (binW / 2 + 0.001), slotY, z, 0, Math.PI / 2, 0);
      }
    }
  }

  // Mast: bracket, post and a cable alongside.
  chassis.add("graphite", rbox(d, 0.07, 0.09, 0.12, 0.02), MAST.x, 0.53, 0);
  chassis.add(
    "metal",
    new CylinderGeometry(0.019, 0.022, MAST.head - 0.52, d.seg),
    MAST.x,
    (MAST.head + 0.52) / 2 - 0.02,
    0,
  );
  chassis.add("graphite", rbox(d, 0.05, 0.03, 0.05, 0.01), MAST.x, 0.92, 0);
  // GNSS puck on the rear corner of the deck.
  chassis.add("graphite", new CylinderGeometry(0.035, 0.04, 0.022, d.seg), -0.62, 0.5, 0.27);
  chassis.add("paint", new CylinderGeometry(0.031, 0.035, 0.008, d.seg), -0.62, 0.515, 0.27);

  chassis.into(body, mats, shadows);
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
    const geo = new PlaneGeometry(0.27, 0.034);
    for (const side of [-1, 1]) {
      const plate = new Mesh(geo, decalMat);
      plate.position.set(0.014, 0.455, side * 0.3402);
      plate.rotation.y = side > 0 ? 0 : Math.PI;
      plate.name = "decal";
      body.add(plate);
    }
  }

  yield;

  // --- Wheels and suspension -----------------------------------------------------------------
  const wheelGroup = wheel(d, mats, shadows);
  const fenderShape = new Shape();
  fenderShape.absarc(0, 0, 0.258, 0.3, Math.PI - 0.3, false);
  fenderShape.absarc(0, 0, 0.246, Math.PI - 0.3, 0.3, true);
  const fender = new ExtrudeGeometry(fenderShape, {
    depth: 0.15,
    bevelEnabled: true,
    bevelThickness: 0.008,
    bevelSize: 0.006,
    bevelOffset: -0.006,
    bevelSegments: 1,
    curveSegments: low ? 6 : 10,
  });
  fender.translate(0, 0, -0.075);
  const wheels: WheelRig[] = [];
  for (const [x, z] of [
    [WHEELBASE / 2, TRACK / 2],
    [WHEELBASE / 2, -TRACK / 2],
    [-WHEELBASE / 2, TRACK / 2],
    [-WHEELBASE / 2, -TRACK / 2],
  ] as const) {
    const sus = new Group();
    sus.position.set(x, WHEEL_R, z);
    const spin = new Group();
    const tyre = wheelGroup.clone();
    if (z < 0) tyre.rotation.x = Math.PI;
    spin.add(tyre);
    sus.add(spin);
    const fparts = new Parts();
    fparts.add("paint", fender, 0, 0, 0);
    fparts.add("graphite", rbox(d, 0.05, 0.02, 0.12, 0.008), 0, 0.235, -Math.sign(z) * 0.1);
    fparts.into(sus, mats, shadows);
    body.add(sus);
    // Trailing arm from a pivot toward the body's middle.
    const armLength = 0.27;
    const arm = new Group();
    arm.position.set(x - Math.sign(x) * armLength, WHEEL_R + 0.02, Math.sign(z) * 0.37);
    const aparts = new Parts();
    aparts.add(
      "graphite",
      rbox(d, armLength + 0.05, 0.05, 0.035, 0.015),
      (Math.sign(x) * armLength) / 2,
      0,
      0,
    );
    aparts.add("metal", new CylinderGeometry(0.026, 0.026, 0.05, d.seg), 0, 0, 0, Math.PI / 2);
    aparts.into(arm, mats, shadows);
    body.add(arm);
    let damper: Mesh | null = null;
    if (!low) {
      damper = new Mesh(new CylinderGeometry(0.016, 0.02, 1, 8), mats.metal);
      damper.castShadow = shadows;
      body.add(damper);
    }
    wheels.push({ x, z, sus, spin, arm, armLength, damper, offset: new Spring(30, 0.55) });
  }

  yield;

  // --- Arm -----------------------------------------------------------------------------------
  const turret = new Group();
  turret.name = "turret";
  turret.position.set(TURRET_AHEAD, DECK_Y, 0);
  body.add(turret);
  new Parts()
    .add("dark", new CylinderGeometry(0.135, 0.14, 0.03, Math.round(d.seg * 1.5)), 0, -0.012, 0)
    .into(turret, mats, shadows);
  const yawNode = new Group();
  turret.add(yawNode);
  const housing = new LatheGeometry(
    [
      [0.001, 0.105],
      [0.09, 0.105],
      [0.112, 0.09],
      [0.122, 0.03],
      [0.124, 0.0],
    ].map(([x, y]) => new Vector2(x, y)),
    Math.round(d.seg * 1.5),
  );
  new Parts()
    .add("paint", housing)
    .add("graphite", rbox(d, 0.15, 0.16, 0.03, 0.012), 0, ARM.SHOULDER - 0.025, 0.075)
    .add("graphite", rbox(d, 0.15, 0.16, 0.03, 0.012), 0, ARM.SHOULDER - 0.025, -0.075)
    .add("metal", new CylinderGeometry(0.052, 0.052, 0.19, d.seg), 0, ARM.SHOULDER, 0, Math.PI / 2)
    .add("dark", new CylinderGeometry(0.03, 0.03, 0.2, d.seg), 0, ARM.SHOULDER, 0, Math.PI / 2)
    .into(yawNode, mats, shadows);
  const shoulder = new Group();
  shoulder.position.set(0, ARM.SHOULDER, 0);
  yawNode.add(shoulder);
  const upper = new Parts()
    .add("paint", rbox(d, ARM.L1 + 0.05, 0.088, 0.1, 0.034, true), ARM.L1 / 2, 0, 0)
    .add("graphite", rbox(d, ARM.L1 - 0.2, 0.036, 0.104, 0.012), ARM.L1 / 2, 0, 0)
    .add(
      "graphite",
      new CylinderGeometry(0.064, 0.064, 0.128, d.seg + 4),
      ARM.L1,
      0,
      0,
      Math.PI / 2,
    )
    .add("metal", new CylinderGeometry(0.036, 0.036, 0.136, d.seg), ARM.L1, 0, 0, Math.PI / 2);
  upper.into(shoulder, mats, shadows);
  const elbow = new Group();
  elbow.position.set(ARM.L1, 0, 0);
  shoulder.add(elbow);
  new Parts()
    .add("paint", rbox(d, ARM.L2 + 0.02, 0.064, 0.07, 0.026, true), ARM.L2 / 2 - 0.005, 0, 0)
    .add("graphite", rbox(d, ARM.L2 - 0.26, 0.026, 0.074, 0.01), ARM.L2 / 2, 0, 0)
    .add("graphite", rbox(d, 0.12, 0.072, 0.078, 0.028, true), 0.1, 0, 0)
    .add("metal", new CylinderGeometry(0.033, 0.033, 0.09, d.seg), ARM.L2, 0, 0, Math.PI / 2)
    .into(elbow, mats, shadows);
  const wrist = new Group();
  wrist.position.set(ARM.L2, 0, 0);
  elbow.add(wrist);
  new Parts()
    .add("graphite", rbox(d, 0.075, 0.1, 0.085, 0.022, true), 0, -0.065, 0)
    .add("paint", rbox(d, 0.08, 0.025, 0.09, 0.01), 0, -0.03, 0)
    .add("metal", rbox(d, 0.032, 0.022, 0.17, 0.008), 0, -0.118, 0)
    .add(
      "glass",
      new CylinderGeometry(0.011, 0.011, 0.01, d.seg),
      0.038,
      -0.07,
      0,
      0,
      0,
      Math.PI / 2,
    )
    .into(wrist, mats, shadows);
  const fingers: Group[] = [];
  for (const side of [-1, 1]) {
    const finger = new Group();
    finger.position.set(0, 0, 0);
    new Parts()
      .add("graphite", rbox(d, 0.032, 0.12, 0.018, 0.007), 0, -0.165, side * 0.009)
      .add("dark", rbox(d, 0.036, 0.03, 0.03, 0.008), 0, -0.118, side * 0.004)
      .add("pink", rbox(d, 0.028, 0.065, 0.006, 0.002), 0, -0.188, -side * 0.002)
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
  pan.position.set(MAST.x, MAST.head, 0);
  body.add(pan);
  const tilt = new Group();
  pan.add(tilt);
  const head = new Parts()
    .add("paint", rbox(d, 0.11, 0.085, 0.27, 0.026, true), 0, 0, 0)
    .add("graphite", rbox(d, 0.02, 0.07, 0.25, 0.012), 0.05, 0, 0)
    .add("graphite", new CylinderGeometry(0.048, 0.052, 0.035, d.seg), 0, 0.06, 0)
    .add("glass", new CylinderGeometry(0.046, 0.046, 0.022, d.seg), 0, 0.087, 0)
    .add("graphite", new CylinderGeometry(0.042, 0.046, 0.014, d.seg), 0, 0.104, 0)
    .add("led", new SphereGeometry(0.009, 8, 6), -0.056, 0.012, 0.09);
  for (const z of [-0.085, 0.085]) {
    head.add("dark", new CylinderGeometry(0.03, 0.03, 0.03, d.seg), 0.06, 0, z, 0, 0, Math.PI / 2);
    head.add(
      "glass",
      new CylinderGeometry(0.022, 0.022, 0.02, d.seg),
      0.07,
      0,
      z,
      0,
      0,
      Math.PI / 2,
    );
  }
  head.add("glass", rbox(d, 0.012, 0.018, 0.05, 0.004), 0.06, -0.022, 0);
  head.into(tilt, mats, shadows);
  const eye = new Group();
  eye.name = "eye";
  eye.position.set(0.08, 0, 0);
  tilt.add(eye);

  yield;

  // --- Bin contents: cut broom piling up ------------------------------------------------------
  const heap = new Group();
  heap.position.set(BIN.x, BIN.floor + 0.02, 0);
  body.add(heap);
  const clumpGeo = new IcosahedronGeometry(0.075, 0);
  const leaf = new MeshStandardMaterial({ color: "#4f6a2a", roughness: 0.85, flatShading: true });
  const bloom = new MeshStandardMaterial({ color: "#c9a826", roughness: 0.8, flatShading: true });
  const clumps: Mesh[] = [];
  for (let i = 0; i < 9; i++) {
    const c = new Mesh(clumpGeo, i % 3 === 2 ? bloom : leaf);
    const a = i * 2.4;
    const r = 0.04 + (i % 4) * 0.045;
    c.position.set(Math.cos(a) * r, 0.03 + Math.floor(i / 4) * 0.05, Math.sin(a) * r * 1.3);
    c.scale.set(1.2 + (i % 3) * 0.3, 0.6, 1 + (i % 2) * 0.4);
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
  const bodyS = {
    pitch: new Spring(9, 0.42),
    roll: new Spring(9, 0.45),
    lift: new Spring(12, 0.5),
  };
  const headS = { pan: new Spring(6, 0.8), tilt: new Spring(6, 0.8) };
  const springs = [
    ...Object.values(joint),
    ...Object.values(bodyS),
    ...Object.values(headS),
    ...wheels.map((w) => w.offset),
  ];

  // Arm waypoints as the grasp point in turret cylinder coordinates (yaw, radius, height):
  // moves between them run along arcs in that space, which reads as a deliberate swing.
  interface Way {
    yaw: number;
    r: number;
    h: number;
  }
  // Folded at rest with the elbow plainly bent (about 25 degrees between the links), low and
  // back over the deck, the gripper hanging just ahead of the nose.
  const REST: Way = { yaw: 0, r: 0.28, h: ARM.SHOULDER - ARM.GRASP + 0.3 };
  // Over the bin's middle, high enough for the hanging plant to clear the rim.
  const BIN_WAY: Way = { yaw: Math.PI, r: TURRET_AHEAD - BIN.x, h: BIN.rim + 0.25 - DECK_Y };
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
    hover: { yaw: 0, r: 0, h: 0 },
    lifted: { yaw: 0, r: 0, h: 0 },
    bin: { ...BIN_WAY },
    pose: { yaw: 0, shoulder: 0, bend: 0 },
    a: {} as RoverState,
    b: {} as RoverState,
  };
  const target = new Vector3();

  let snapNext = true;
  let lastT: number | null = null;
  // The last call's inputs, copied into fixed storage (update runs every frame: no garbage).
  const lastState: RoverState = { x: 0, z: 0, heading: 0, row: 0, pull: null, covered: 0 };
  const lastPull = { target: 0, phase: 0 };
  let lastPlan: Plan | null = null;
  let lastTime = 0;
  const bodySprings = [
    ...Object.values(bodyS),
    ...Object.values(headS),
    ...wheels.map((w) => w.offset),
  ];
  const jointSprings = Object.values(joint);
  const contact = [0, 0, 0, 0];

  const speedAt = (plan: Plan, t: number) => {
    const h = 0.06;
    roverAt(plan, t - h, tmp.a);
    roverAt(plan, t + h, tmp.b);
    return Math.hypot(tmp.b.x - tmp.a.x, tmp.b.z - tmp.a.z) / (2 * h);
  };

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

    // Body on the ground: a plane through the four contacts, the twist taken by the springs.
    const ch = Math.cos(state.heading);
    const sh = Math.sin(state.heading);
    for (let i = 0; i < wheels.length; i++) {
      const w = wheels[i];
      if (w) contact[i] = heightAt(state.x + w.x * ch + w.z * sh, state.z - w.x * sh + w.z * ch);
    }
    const hFR = contact[0] ?? 0;
    const hFL = contact[1] ?? 0;
    const hRR = contact[2] ?? 0;
    const hRL = contact[3] ?? 0;
    const centre = (hFR + hFL + hRR + hRL) / 4;
    const pull = state.pull;
    const phase = pull ? pull.phase : -1;
    const tgt = pull ? plan.targets[pull.target] : undefined;
    object.position.set(state.x, centre, state.z);
    object.rotation.y = state.heading;
    // Squat and dive with acceleration, from the plan so a scrub gives the same pose.
    const accel = (speedAt(plan, t + 0.15) - speedAt(plan, t - 0.15)) / 0.3;
    // Which side the current plant is on (+1 right / +z).
    let side = 0;
    if (tgt) side = Math.sign((tgt.x - state.x) * sh + (tgt.z - state.z) * ch) || 1;
    const tug = pull
      ? smooth(P.closed - 0.02, P.closed + 0.05, phase) *
        (1 - smooth(P.lifted - 0.04, P.lifted + 0.06, phase))
      : 0;
    bodyS.pitch.target =
      Math.atan2((hFR + hFL - hRR - hRL) / 2, WHEELBASE) + clamp(accel * 0.012, -0.035, 0.035);
    bodyS.roll.target = Math.atan2((hFL + hRL - hFR - hRR) / 2, TRACK) + side * 0.018 * tug;
    bodyS.lift.target = -0.012 * tug;
    const twist = clamp((hFR + hRL - hFL - hRR) / 4, -0.05, 0.05);
    for (let i = 0; i < wheels.length; i++) {
      const w = wheels[i];
      if (w) w.offset.target = i === 0 || i === 3 ? twist : -twist;
    }

    // Head: glance toward the plant being pulled.
    if (tgt && phase < P.bin) {
      const lx = (tgt.x - state.x) * ch - (tgt.z - state.z) * sh - MAST.x;
      const lz = (tgt.x - state.x) * sh + (tgt.z - state.z) * ch;
      headS.pan.target = clamp(Math.atan2(-lz, lx) * 0.55, -0.8, 0.8);
      headS.tilt.target = -0.2;
    } else {
      headS.pan.target = 0;
      headS.tilt.target = -0.12;
    }

    for (const s of bodySprings) {
      if (snap) s.snap();
      else s.step(step);
    }
    body.rotation.set(bodyS.roll.x, 0, bodyS.pitch.x);
    body.position.y = bodyS.lift.x;
    pan.rotation.y = headS.pan.x;
    tilt.rotation.z = headS.tilt.x;

    // Wheels: roll by distance travelled, the right side further on the left-hand U-turns.
    const seg = segmentAt(plan, clamp(t, 0, plan.duration));
    const r = ROW_SPACING / 2;
    let turned = state.row * Math.PI;
    let along = state.covered / ROW_SPACING + state.row * Math.PI * r;
    if (seg.kind === "turn") {
      const f = clamp((t - seg.t0) / (seg.t1 - seg.t0));
      turned += f * Math.PI;
      along += f * Math.PI * r;
    }
    for (const w of wheels) {
      const s = along + Math.sign(w.z) * turned * (TRACK / 2);
      w.spin.rotation.z = -s / WHEEL_R;
      const y = WHEEL_R + w.offset.x;
      w.sus.position.y = y;
      w.arm.rotation.z =
        Math.sign(w.x) * Math.asin(clamp((y - WHEEL_R - 0.02) / w.armLength, -1, 1));
      if (w.damper) {
        const ax = w.x - Math.sign(w.x) * 0.06;
        const az = Math.sign(w.z) * 0.37;
        tmp.v.set(ax, y + 0.03, az);
        tmp.w.set(ax - Math.sign(w.x) * 0.1, 0.43, Math.sign(w.z) * 0.355);
        w.damper.position.copy(tmp.v).add(tmp.w).multiplyScalar(0.5);
        w.damper.scale.set(1, tmp.v.distanceTo(tmp.w), 1);
        w.damper.quaternion.setFromUnitVectors(UP, tmp.w.sub(tmp.v).normalize());
      }
    }

    object.updateWorldMatrix(true, true);
    // World down and the plant, in the turret's frame.
    turret.getWorldQuaternion(tmp.q).invert();
    const down = tmp.down.set(0, -1, 0).applyQuaternion(tmp.q);

    // Arm pose for this moment of the pull.
    const pose = tmp.pose;
    let grip = 0.15;
    if (tgt && pull) {
      target.set(tgt.x, tgt.y + GRASP_HEIGHT, tgt.z);
      const local = turret.worldToLocal(tmp.v.copy(target));
      const hover = wayOf(local, tmp.hover);
      hover.h += 0.78;
      const lifted = wayOf(local, tmp.lifted);
      lifted.h += 0.62;
      const bin = tmp.bin;
      bin.yaw = (hover.yaw >= 0 ? 1 : -1) * Math.PI;
      if (phase < P.hover) {
        arc(REST, hover, ease(phase / P.hover), 0.12, down, pose);
      } else if (phase < P.grip) {
        const u = ease((phase - P.hover) / (P.grip - P.hover));
        aimArm(tmp.w.copy(local).setY(local.y + 0.78 * (1 - u)), down, pose, hover.yaw);
      } else if (phase < P.closed) {
        aimArm(local, down, pose, hover.yaw);
      } else if (phase < P.lifted) {
        const u = smooth(0, 1, (phase - P.closed) / (P.lifted - P.closed));
        aimArm(tmp.w.copy(local).setY(local.y + 0.62 * u), down, pose, hover.yaw);
      } else if (phase < P.bin) {
        arc(lifted, bin, ease((phase - P.lifted) / (P.bin - P.lifted)), 0.12, down, pose);
      } else if (phase < P.back) {
        arc(bin, bin, 0, 0, down, pose);
      } else {
        arc(bin, REST, ease((phase - P.back) / (1 - P.back)), 0.18, down, pose);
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
    for (const s of jointSprings) {
      if (snap) s.snap();
      else s.step(step);
    }
    yawNode.rotation.y = joint.yaw.x;
    shoulder.rotation.z = joint.shoulder.x;
    elbow.rotation.z = -joint.bend.x;
    // The wrist levels the gripper: in-plane angle of world down, minus the chain above it.
    wrist.rotation.z = downAngle(down, joint.yaw.x) + Math.PI / 2 - joint.shoulder.x + joint.bend.x;
    const g = clamp(joint.grip.x, -0.05, 1.05);
    const half = lerp(0.07, 0.016, g);
    for (let i = 0; i < fingers.length; i++) {
      const f = fingers[i];
      if (f) f.position.z = (i === 0 ? -1 : 1) * half;
    }

    // Status light breathes.
    (mats.led as MeshStandardMaterial).emissiveIntensity = 1.6 + 0.8 * Math.sin(t * 2.6) ** 2;

    // Cut broom in the bin.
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
    const tau = (phase - P.closed) * PULL_SECONDS;
    // Tug wobble, then the swing's lag and lead, then a decaying pendulum.
    let lean = 0.1 * Math.sin(tau * 11) * Math.exp(-tau * 2.5);
    if (phase >= P.lifted) {
      const s = clamp((phase - P.lifted) / (P.bin - P.lifted));
      lean += -0.32 * Math.sin(2 * Math.PI * s) * (1 - 0.4 * s);
      const after = Math.max(0, phase - P.bin) * PULL_SECONDS;
      lean += 0.12 * Math.sin(after * 9) * Math.exp(-after * 3) * (phase >= P.bin ? 1 : 0);
    }
    if (phase >= P.release) {
      const fall = (phase - P.release) * PULL_SECONDS;
      out.root.y -= 4.9 * fall * fall;
      lean += fall * 3;
      body.localToWorld(tmp.v.set(BIN.x, BIN.floor, 0));
      if (out.root.y < tmp.v.y + 0.02) return null;
    }
    out.lean = lean;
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
