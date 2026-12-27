/**
 * Stretch 3 picking something up and putting it down somewhere else. It plans the way a person
 * would check it: can it be lifted at all, where to stand, and does the arm fit in there without
 * touching anything, tried pose by pose in the same physics. The base brings the gripper in line
 * (the arm only reaches out to the robot's right), the lift and arm do the rest.
 *
 * Everything here is in the physics frame (Z up). In the robot's own frame +X is forward and the
 * arm reaches along -Y.
 */
import type { EventCode, MjData, MjModel, Mujoco } from "./engine";
import { at, mul, rotate, type QuatWXYZ, type Vec3 } from "./frame";
import { cellOf, free, reach, type Grid } from "./planner";
import type { RobotSpec } from "./robots";

/** Heaviest thing it lifts, kg (Hello Robot's figure for Stretch 3 with the arm in). */
const PAYLOAD = 2;
/** Widest thing that fits between the open fingertips with room to spare, m. */
const GRIP = 0.105;
const LIFT = 1.1; // m, travel
const REACH = 0.52; // m, travel
/** How far the gripper stays off a thing before it moves in, m; less from above, where a
 * tabletop is near the top of the lift's travel. */
const NEAR = 0.12;
const ABOVE = 0.08;
const OPEN = 0.04;
const SHUT = -0.02;
const DOWN = -1.55;
/** Gripper tilts to try, best first: straight down, slanted, level. */
const PITCHES = [DOWN, -0.8, 0];
const SPEED = { lift: 0.15, arm: 0.15, yaw: 1.5, pitch: 1.5 }; // m/s and rad/s
const CLOSE_ENOUGH = { lift: 0.008, arm: 0.012, yaw: 0.05, pitch: 0.05 };
const TOO_FAR = { lift: 0.03, arm: 0.03, yaw: 0.2, pitch: 0.2 };
const ARM_JOINTS = ["joint_arm_l0", "joint_arm_l1", "joint_arm_l2", "joint_arm_l3"];
const FINGERS = ["joint_gripper_finger_left_open", "joint_gripper_finger_right_open"];

interface Pose {
  lift: number;
  arm: number;
  yaw: number;
  pitch: number;
}
type Axis = keyof Pose;
const AXES: Axis[] = ["lift", "arm", "yaw", "pitch"];
/** Folded over the base, as it drives. */
export const STOWED: Pose = { lift: 0.3, arm: 0, yaw: 3.14, pitch: -0.4 };

interface Stand {
  x: number;
  y: number;
  yaw: number;
  floor: number;
}
interface Held {
  offset: Vec3;
  quat: QuatWXYZ;
}
/** The rubber pads at one gripper opening. They swing on an arc: back towards the wrist as they close. */
interface Jaw {
  grip: number;
  /** Between the pads, m. */
  gap: number;
  /** Pad middles behind the grasp point, along the gripper, m. */
  back: number;
}
/** Taking hold of something: where the grasp point goes, how far open, and how far the gripper
 * follows its pads forward while they close, so they shut where they were put. */
interface Hold {
  aim: Vec3;
  width: number;
  open: number;
  follow: number;
}
interface Way {
  stand: Stand;
  pitch: number;
}
export interface Problem {
  code: EventCode;
  why: string;
}
type Step =
  | { to: Partial<Pose> }
  | { grip: number; follow?: { by: number; from: number; to: number } }
  | { wait: number }
  | { run: () => Problem | undefined };

export interface Host {
  mj: Mujoco;
  model: MjModel;
  data: MjData;
  /** As wide as it is now, load included. */
  robot(): RobotSpec;
  /** Base position, heading. */
  pose(): [number, number, number, number];
  grid(): Grid;
  /** Rebuild the grid without the thing in the gripper, and drive as wide as the load. */
  carry(radius: number): void;
  drive(to: [number, number]): Problem | undefined;
}

export interface Load {
  body: number;
  movable: boolean;
  mass: number;
  parts: number[][];
}

/** Set the arm's joints in `data` to a pose, gripper opening included. */
export function setArm(model: MjModel, data: MjData, pose: Pose, grip: number) {
  const q = data.qpos;
  const set = (joint: string, value: number) => {
    q[at(model.jnt_qposadr, model.jnt(joint).id)] = value;
  };
  set("joint_lift", pose.lift);
  for (const j of ARM_JOINTS) set(j, pose.arm / 4);
  set("joint_wrist_yaw", pose.yaw);
  set("joint_wrist_pitch", pose.pitch);
  set("joint_wrist_roll", 0);
  set("joint_gripper_slide", grip);
  for (const j of FINGERS) set(j, 10 * grip);
}

/** Motor targets, in the order robot.json lists them after the two wheels. */
export function setMotors(data: MjData, pose: Pose, grip: number) {
  data.ctrl.set([pose.lift, pose.arm, pose.yaw, pose.pitch, 0, grip], 2);
}

/** Half sizes of a rubber fingertip pad, m. */
const PAD = [0.02, 0.02, 0.01];
/** Half a pad's height with the gripper at this tilt, with a little for its splay. */
const padHalf = (pitch: number) =>
  0.02 * Math.abs(Math.sin(pitch)) + 0.02 * Math.cos(pitch) + 0.004;
/** So many metres along the way the gripper points, robot frame. */
const pointing = (pitch: number, m: number): Vec3 => [0, -m * Math.cos(pitch), m * Math.sin(pitch)];
const aboutZ = (a: number): QuatWXYZ => [Math.cos(a / 2), 0, 0, Math.sin(a / 2)];
const SLIPPED: Problem = { code: "slipped", why: "Couldn't hold on to it" };
const cm = (m: number) => `${Math.round(m * 100)} cm`;
const wrap = (a: number) => Math.atan2(Math.sin(a), Math.cos(a));
const clamp = (x: number, most: number) => Math.max(-most, Math.min(most, x));

export class Arm {
  /** True while the arm or the last few centimetres of parking are under way. */
  busy = false;
  private probe: MjData;
  private home = new Map<number, Vec3>(); // grasp point per tilt, robot frame, lift and arm at 0
  private jaws: Jaw[] = []; // from shut to open
  private steps: Step[] = [];
  private goal: Pose = { ...STOWED };
  private now: Pose = { ...STOWED };
  private grip = 0;
  private since = 0;
  private dock?: { stand: Stand; aim: Vec3; stage: "face" | "line" };
  private holding?: { offset: Vec3; quat: QuatWXYZ; gap: number };
  private pitch = DOWN;
  private site: number;
  /** The thing's middle, in its own frame. */
  private middle: Vec3;
  private lifted = false;
  private release?: Hold;
  private next?: () => Problem | undefined;

  constructor(
    private host: Host,
    private load: Load,
    private to: Vec3,
  ) {
    const v = this.shape();
    this.middle = [0, 1, 2].map(
      (k) => (Math.min(...v.map((p) => at(p, k))) + Math.max(...v.map((p) => at(p, k)))) / 2,
    ) as Vec3;
    this.probe = new host.mj.MjData(host.model);
    this.site = host.model.site("grasp").id;
    for (const pitch of PITCHES) {
      this.put({ x: 0, y: 0, yaw: 0, floor: 0 }, { lift: 0, arm: 0, yaw: 0, pitch }, SHUT);
      host.mj.mj_forward(host.model, this.probe);
      this.home.set(pitch, this.tip(this.probe));
    }
    for (let k = 0; k <= 24; k++) this.jaws.push(this.jaw(SHUT + ((OPEN - SHUT) * k) / 24));
  }

  dispose() {
    this.probe.delete();
  }

  /** Plan the whole job and set off, or say why it can't be done. */
  begin(): Problem | undefined {
    this.goal = { ...STOWED };
    this.now = { ...STOWED };
    this.grip = 0;
    this.steps = [];
    this.busy = false;
    this.holding = undefined;
    this.lifted = false;
    this.dock = undefined;
    const { load } = this;
    if (!load.movable) return { code: "fixed", why: "That is fixed in place" };
    if (load.mass > PAYLOAD)
      return {
        code: "too-heavy",
        why: `Weighs about ${load.mass.toFixed(1)} kg: it lifts ${PAYLOAD} kg`,
      };
    let problem: Problem | undefined;
    for (const pitch of PITCHES) {
      const from = this.waysToPick(pitch);
      if ("code" in from) {
        problem ??= from;
        continue;
      }
      // Putting it down is checked before picking it up, with the thing held as planned.
      const hold = this.take(pitch, from.stand.yaw);
      if (!hold) continue;
      const { aim, follow } = hold;
      const { quat, pos } = this.object();
      const ahead = rotate(aboutZ(from.stand.yaw), pointing(pitch, follow));
      const turn = aboutZ(-from.stand.yaw);
      const held = {
        offset: rotate(turn, [
          pos[0] - aim[0] - ahead[0],
          pos[1] - aim[1] - ahead[1],
          pos[2] - aim[2] - ahead[2],
        ]),
        quat: mul(turn, quat),
      };
      const down = this.waysToPlace(pitch, held);
      if ("code" in down) {
        problem = down;
        continue;
      }
      this.pitch = pitch;
      return this.go(from.stand, aim, () => this.pickUp());
    }
    return problem;
  }

  /** The base reached the stand: park it exactly, then the arm's turn. */
  arrived() {
    this.busy = true;
  }

  /** One control tick while busy: wheel speeds, or how it went wrong, or true when all is done. */
  tick(t: number, dt: number): [number, number] | Problem | true {
    if (this.dock) {
      const speeds = this.park(this.dock);
      if (speeds) return speeds;
      this.dock = undefined;
      const problem = this.next?.();
      if (problem) return problem;
      this.since = t;
    }
    const lost = this.lost();
    if (lost) return lost;
    const step = this.steps[0];
    if (!step) {
      this.busy = false;
      return this.holding ? [0, 0] : true;
    }
    if ("run" in step) {
      this.steps.shift();
      const problem = step.run();
      this.since = t;
      if (problem) return problem;
    } else if ("wait" in step) {
      if (t - this.since >= step.wait) this.done(t);
    } else if ("grip" in step) {
      const turn = clamp(step.grip - this.grip, 0.08 * dt);
      this.grip += turn;
      // Slide along the gripper's own line while the fingers pass between the two openings.
      if (step.follow) {
        const { by, from, to } = step.follow;
        const share = Math.abs(turn / (to - from));
        const inside = (this.grip - from) * (this.grip - to) <= 1e-9;
        if (inside && turn) {
          this.now.lift += pointing(this.now.pitch, by * share)[2];
          this.now.arm -= pointing(this.now.pitch, by * share)[1];
        }
      }
      if (this.grip === step.grip && t - this.since > 1.2) this.done(t);
    } else {
      Object.assign(this.goal, step.to);
      let moving = false;
      for (const axis of AXES) {
        const left = this.goal[axis] - this.now[axis];
        this.now[axis] += clamp(left, SPEED[axis] * dt);
        if (Math.abs(left) > 1e-6) moving = true;
      }
      if (moving) this.since = t;
      else {
        const off = this.off();
        if (AXES.every((axis) => off[axis] < CLOSE_ENOUGH[axis])) this.done(t);
        else if (t - this.since > 1.5) {
          if (AXES.some((axis) => off[axis] > TOO_FAR[axis]))
            return { code: "arm-blocked", why: "Its arm ran into something" };
          this.done(t);
        }
      }
    }
    this.hold();
    return [0, 0];
  }

  /** Something it was carrying is no longer in the gripper. */
  lost(): Problem | undefined {
    if (!this.holding) return;
    const tip = this.world(this.host.data);
    const { pos, quat } = this.object();
    const c = rotate(quat, this.middle);
    const gap = Math.hypot(pos[0] + c[0] - tip[0], pos[1] + c[1] - tip[1], pos[2] + c[2] - tip[2]);
    if (gap > this.holding.gap + 0.05)
      return this.lifted ? { code: "dropped", why: "Dropped it" } : SLIPPED;
  }

  get loaded() {
    return !!this.holding;
  }

  /** Keep the motors on their targets (also while driving). */
  hold() {
    setMotors(this.host.data, this.now, this.grip);
  }

  // --- the job, step by step ---

  private go(stand: Stand, aim: Vec3, next: () => Problem | undefined): Problem | undefined {
    this.dock = { stand, aim, stage: "face" };
    this.next = next;
    this.busy = false;
    return this.host.drive([stand.x, stand.y]);
  }

  private pickUp() {
    const { pitch } = this;
    const stand = this.here();
    const hold = this.take(pitch, stand.yaw);
    const moves = hold && this.moves(stand, hold.aim, pitch);
    if (!moves) return { code: "out-of-reach" as const, why: "Can't quite reach it" };
    const before = this.bottom();
    this.steps = [
      { grip: hold.open },
      ...moves.map((to) => ({ to })),
      {
        grip: SHUT,
        follow: { by: hold.follow, from: hold.open, to: this.jawFor(hold.width).grip },
      },
      {
        run: () => {
          this.release = hold;
          const tip = this.world(this.host.data);
          const { pos, quat } = this.object();
          const turn = aboutZ(-this.here().yaw);
          const c = this.centre();
          const offset: Vec3 = [pos[0] - tip[0], pos[1] - tip[1], pos[2] - tip[2]];
          this.holding = {
            offset: rotate(turn, offset),
            quat: mul(turn, quat),
            gap: Math.hypot(c[0] - tip[0], c[1] - tip[1], c[2] - tip[2]),
          };
          return undefined;
        },
      },
      {
        to: {
          lift: Math.min(LIFT, this.last(moves).lift + pointing(pitch, hold.follow)[2] + 0.1),
        },
      },
      {
        run: () => {
          if (this.bottom() < before + 0.05) return SLIPPED;
          this.lifted = true;
          this.steps.push(...this.fold(pitch), { run: () => this.carryOn() });
          return undefined;
        },
      },
    ];
  }

  private carryOn(): Problem | undefined {
    const { holding, host } = this;
    if (!holding) return;
    // As wide as whatever sticks out furthest, gripper and load.
    const here = this.here();
    const far = this.corners().map((p) => Math.hypot(p[0] - here.x, p[1] - here.y));
    const tip = this.world(host.data);
    far.push(Math.hypot(tip[0] - here.x, tip[1] - here.y) + 0.05);
    host.carry(Math.max(host.robot().radius, ...far));
    const way = this.waysToPlace(this.pitch, holding);
    if ("code" in way) return way;
    return this.go(way.stand, this.above(holding, way.stand.yaw), () => this.putDown());
  }

  private putDown() {
    const { holding, pitch } = this;
    if (!holding) return;
    const stand = this.here();
    const aim = this.above(holding, stand.yaw);
    const moves = this.moves(stand, aim, pitch, this.now.lift);
    if (!moves) return { code: "out-of-reach" as const, why: "Can't quite reach that spot" };
    const end = this.last(moves);
    const { open, follow, width } = this.release ?? { open: OPEN, follow: 0, width: 0 };
    const [, dy, dz] = pointing(pitch, -follow);
    const off = { ...end, lift: end.lift + dz, arm: end.arm - dy };
    this.steps = [
      ...moves.map((to) => ({ to })),
      {
        run: () => {
          this.holding = undefined;
          return undefined;
        },
      },
      { grip: open, follow: { by: -follow, from: this.jawFor(width).grip, to: open } },
      { to: this.back(off, pitch) },
      { wait: 1 },
      { run: () => this.check() },
    ];
  }

  /** Did it stay where it was put? */
  private check(): Problem | undefined {
    const c = this.centre();
    const off = Math.hypot(c[0] - this.to[0], c[1] - this.to[1]);
    const drop = this.to[2] - this.bottom();
    if (drop > 0.05) return { code: "misplaced", why: `It fell ${cm(drop)} after it let go` };
    if (off > 0.1) return { code: "misplaced", why: `It ended up ${cm(off)} from the spot` };
  }

  // --- where to stand, and does the arm fit ---

  private waysToPick(pitch: number): Way | Problem {
    // The pads can't go lower than what it stands on, so a flat thing gives them only an edge to
    // hold, and it works loose on the way.
    const tall = 2 * (this.centre()[2] - this.bottom());
    if (this.pads(pitch)[2] > this.bottom() + tall - (pitch === DOWN ? 0.002 : 0.01))
      return { code: "too-flat", why: `Only ${cm(tall)} tall: too flat for its fingers` };
    let wide = Infinity;
    // Headings are tried from the one where the fingers close squarely on its narrowest side.
    let square = 0;
    let narrow = Infinity;
    for (let yaw = 0; yaw < Math.PI; yaw += Math.PI / 36) {
      const width = this.width(yaw, this.pads(pitch)[2], pitch);
      if (width !== undefined && width < narrow - 1e-4) [narrow, square] = [width, yaw];
    }
    const way = this.search(
      pitch,
      (yaw) => {
        const hold = this.take(pitch, yaw);
        if (!hold) return;
        const { aim, width, open } = hold;
        wide = Math.min(wide, width);
        return width <= GRIP ? { aim, open, snag: 5 * (width - narrow) } : undefined;
      },
      "it",
      square,
    );
    if (wide > GRIP && wide < Infinity)
      return {
        code: "too-wide",
        why: `${Math.round(wide * 100)} cm across: its gripper takes ${cm(GRIP - 0.005)}`,
      };
    return way;
  }

  private waysToPlace(pitch: number, held: Held): Way | Problem {
    let hit = true;
    const way = this.search(
      pitch,
      (yaw) => {
        const aim = this.above(held, yaw);
        const turn = aboutZ(yaw);
        const o = rotate(turn, held.offset);
        const thing = {
          pos: [aim[0] + o[0], aim[1] + o[1], aim[2] + o[2]] as Vec3,
          quat: mul(turn, held.quat),
        };
        if (this.clash(undefined, thing)) return;
        hit = false;
        return { aim, held };
      },
      "that spot",
    );
    if (hit) return { code: "spot-taken", why: "Something is in the way on that spot" };
    return way;
  }

  /**
   * Every heading and arm length that puts the gripper on the aim, nearest to drive to first,
   * until one is found where the arm gets in and out without touching anything.
   */
  private search(
    pitch: number,
    aimAt: (yaw: number) => { aim: Vec3; held?: Held; open?: number; snag?: number } | undefined,
    what: string,
    square = 0,
  ): Way | Problem {
    const { host } = this;
    const grid = host.grid();
    const [x0, y0] = host.pose();
    const cost = reach(grid, host.robot(), [x0, y0]);
    const home = this.home.get(pitch) ?? [0, 0, 0];
    const found: {
      stand: Stand;
      cost: number;
      aim: Vec3;
      held?: Held;
      open?: number;
    }[] = [];
    let room = false;
    for (let k = 0; k < 24; k++) {
      const yaw = square + (k * Math.PI) / 12;
      const target = aimAt(yaw);
      if (!target) continue;
      for (let arm = 0; arm <= REACH; arm += 0.065) {
        const o = rotate(aboutZ(yaw), [home[0], home[1] - arm, 0]);
        const x = target.aim[0] - o[0];
        const y = target.aim[1] - o[1];
        const [i, j] = cellOf(grid, x, y);
        if (!free(grid, host.robot(), i, j)) continue;
        room = true;
        const c = at(cost, j * grid.nx + i);
        if (!Number.isFinite(c)) continue;
        // A little further is worth it to keep the arm short.
        const stand = { x, y, yaw, floor: at(grid.floor, j * grid.nx + i) };
        found.push({ stand, cost: c + arm + (target.snag ?? 0), ...target });
      }
    }
    if (!found.length)
      return room
        ? {
            code: "no-route",
            why: `No way to ${what} for a ${cm(2 * host.robot().radius)} wide robot`,
          }
        : { code: "out-of-reach", why: `No room to stand within reach of ${what}` };
    found.sort((a, b) => a.cost - b.cost);
    let high = true;
    for (const { stand, aim, held, open } of found) {
      const moves = this.moves(
        stand,
        aim,
        pitch,
        held ? this.carryLift(pitch, held) : undefined,
        0.02,
      );
      if (!moves) continue;
      high = false;
      if (this.fits(stand, moves, held, open)) return { stand, pitch };
    }
    return high
      ? { code: "out-of-reach", why: `Can't reach ${what}: too high, too low or too deep` }
      : { code: "arm-blocked", why: `No clear way in for its arm to ${what}` };
  }

  /**
   * Arm poses from folded (or carrying) to the aim, or nothing when it is out of range. A plan
   * keeps `spare` of the travel in hand, because the base never parks exactly where it should.
   */
  private moves(
    stand: Stand,
    aim: Vec3,
    pitch: number,
    carrying?: number,
    spare = 0,
  ): Pose[] | undefined {
    const home = this.home.get(pitch) ?? [0, 0, 0];
    const p = rotate(aboutZ(-stand.yaw), [aim[0] - stand.x, aim[1] - stand.y, 0]);
    const end: Pose = {
      lift: aim[2] - stand.floor - home[2],
      arm: home[1] - p[1],
      yaw: 0,
      pitch,
    };
    const off = this.back(end, pitch);
    for (const s of [end, off])
      if (s.lift < spare || s.lift > LIFT - spare || s.arm < spare || s.arm > REACH - spare) return;
    if (pitch === DOWN) {
      // Up over the base, out, then straight down.
      const over = { ...off, lift: Math.max(off.lift, carrying ?? 0.45) };
      const up = { ...over, arm: 0 };
      return [
        ...(carrying === undefined
          ? [
              { ...up, yaw: STOWED.yaw, pitch: STOWED.pitch },
              { ...up, yaw: STOWED.yaw },
            ]
          : []),
        up,
        over,
        off,
        end,
      ];
    }
    const side = { ...off, arm: 0, yaw: carrying === undefined ? STOWED.yaw : SIDE };
    return [
      ...(carrying === undefined ? [{ ...side, pitch: STOWED.pitch }] : []),
      side,
      { ...side, yaw: 0 },
      off,
      end,
    ];
  }

  /** From the end pose, back out the way the gripper points. */
  private back(end: Pose, pitch: number): Pose {
    return pitch === DOWN
      ? { ...end, lift: end.lift + ABOVE }
      : {
          ...end,
          lift: end.lift - NEAR * Math.sin(pitch),
          arm: end.arm - NEAR * Math.cos(pitch),
        };
  }

  /** Arm in with the load, ready to drive. */
  private fold(pitch: number): Step[] {
    return pitch === DOWN
      ? [
          { to: { lift: Math.max(this.now.lift, this.carryLift(pitch, this.holding)) } },
          { to: { arm: 0 } },
          { to: { lift: this.carryLift(pitch, this.holding) } },
        ]
      : [{ to: { arm: 0 } }, { to: { yaw: SIDE } }];
  }

  /** Lift that keeps the load clear of the base while driving. */
  private carryLift(pitch: number, held?: Held) {
    if (pitch !== DOWN) return 0;
    let low = 0;
    if (held)
      for (const p of this.shape()) low = Math.min(low, rotate(held.quat, p)[2] + held.offset[2]);
    return Math.min(LIFT, Math.max(0.45, 0.28 - low));
  }

  private fits(stand: Stand, moves: Pose[], held?: Held, open = 0) {
    for (let i = moves.length - 1; i > 0; i--) {
      const [a, b] = [moves[i - 1], moves[i]];
      if (!a || !b) continue;
      for (const s of [1, 2 / 3, 1 / 3, 0]) {
        const pose = { ...b };
        for (const axis of AXES) pose[axis] = a[axis] + (b[axis] - a[axis]) * s;
        // The last move is the one that may touch the thing itself.
        if (this.clash({ stand, pose, grip: open }, undefined, !!held || i === moves.length - 1))
          return false;
      }
    }
    return true;
  }

  /** Whether the robot at this pose (or the thing, put there) would touch the place. */
  private clash(
    robot?: { stand: Stand; pose: Pose; grip: number },
    thing?: { pos: Vec3; quat: QuatWXYZ },
    touchThing = false,
  ) {
    const { mj, model } = this.host;
    const { probe, load } = this;
    this.put(
      robot?.stand ?? { x: 0, y: 0, yaw: 0, floor: -50 },
      robot?.pose ?? STOWED,
      robot?.grip ?? 0,
    );
    if (thing) {
      const a = at(model.jnt_qposadr, at(model.body_jntadr, load.body));
      probe.qpos.set([...thing.pos, ...thing.quat], a);
    }
    mj.mj_forward(model, probe);
    const contacts = probe.contact;
    let hit = false;
    for (let i = 0; i < probe.ncon && !hit; i++) {
      const c = contacts.get(i);
      if (!c) continue;
      const a = at(model.geom_bodyid, c.geom1);
      const b = at(model.geom_bodyid, c.geom2);
      const deep = c.dist < -0.002;
      c.delete();
      if (!deep) continue;
      if (thing) hit = a === load.body || b === load.body;
      else {
        const first = model.body("robot").id; // the robot's bodies come last
        if (a >= first === b >= first) continue;
        hit = !(touchThing && (a === load.body || b === load.body));
      }
    }
    contacts.delete();
    return hit;
  }

  private put(stand: Stand, pose: Pose, grip: number) {
    const { model, data } = this.host;
    const { probe } = this;
    probe.qpos.set(data.qpos);
    const a = at(model.jnt_qposadr, model.jnt("robot").id);
    // A hair above the floor, so standing on it isn't a clash.
    probe.qpos.set([stand.x, stand.y, stand.floor + 0.004, ...aboutZ(stand.yaw)], a);
    setArm(model, probe, pose, grip);
  }

  // --- parking and measuring ---

  /** Turn to the stand's heading, then roll until the gripper is in line. Nothing when parked. */
  private park(dock: { stand: Stand; aim: Vec3; stage: "face" | "line" }) {
    const [x, y, yaw] = this.host.pose();
    const turn = wrap(dock.stand.yaw - yaw);
    if (dock.stage === "face") {
      if (Math.abs(turn) > 0.008)
        return [0, clamp(3 * turn, this.holding ? 0.5 : 1)] as [number, number];
      dock.stage = "line";
    }
    const home = this.home.get(this.pitch) ?? [0, 0, 0];
    const p = rotate(aboutZ(-yaw), [dock.aim[0] - x, dock.aim[1] - y, 0]);
    const off = p[0] - home[0];
    if (Math.abs(off) > 0.004 && Math.abs(off) < 0.3)
      return [clamp(2 * off, 0.08), clamp(2 * turn, 0.3)] as [number, number];
  }

  private here(): Stand {
    const { host } = this;
    const [x, y, yaw] = host.pose();
    return { x, y, yaw, floor: at(host.data.xpos, 3 * host.model.body("robot").id + 2) };
  }

  /** How far each joint is from where it was sent. */
  private off(): Pose {
    const { model, data } = this.host;
    const q = (joint: string) => at(data.qpos, at(model.jnt_qposadr, model.jnt(joint).id));
    return {
      lift: Math.abs(q("joint_lift") - this.now.lift),
      arm: Math.abs(ARM_JOINTS.reduce((sum, j) => sum + q(j), 0) - this.now.arm),
      yaw: Math.abs(q("joint_wrist_yaw") - this.now.yaw),
      pitch: Math.abs(q("joint_wrist_pitch") - this.now.pitch),
    };
  }

  private done(t: number) {
    this.steps.shift();
    this.since = t;
  }

  private last(moves: Pose[]): Pose {
    return moves[moves.length - 1] ?? STOWED;
  }

  private world(data: MjData): Vec3 {
    const s = 3 * this.site;
    return [at(data.site_xpos, s), at(data.site_xpos, s + 1), at(data.site_xpos, s + 2)];
  }
  /** Grasp point with the robot at the origin. */
  private tip(data: MjData): Vec3 {
    const p = this.world(data);
    return [p[0], p[1], p[2] - 0.004];
  }

  /** Measure the pads with the gripper level and straight out (they are 4 x 4 x 2 cm). */
  private jaw(grip: number): Jaw {
    const { model, mj } = this.host;
    this.put({ x: 0, y: 0, yaw: 0, floor: 0 }, { lift: 0, arm: 0, yaw: 0, pitch: 0 }, grip);
    mj.mj_forward(model, this.probe);
    const { site_xpos: p, site_xmat: m } = this.probe;
    const [l, r] = [model.site("pad_left").id, model.site("pad_right").id];
    const half = (s: number) =>
      PAD.reduce((sum, size, k) => sum + size * Math.abs(at(m, 9 * s + k)), 0);
    return {
      grip,
      gap: Math.abs(at(p, 3 * l) - at(p, 3 * r)) - half(l) - half(r),
      back: (at(p, 3 * l + 1) + at(p, 3 * r + 1)) / 2 - this.world(this.probe)[1],
    };
  }
  /** The first opening that lets this width in. */
  private jawFor(width: number): Jaw {
    const found = this.jaws.find((j) => j.gap >= width) ?? this.jaws[this.jaws.length - 1];
    return found ?? { grip: OPEN, gap: 0, back: 0 };
  }

  private object() {
    const { xpos, xquat } = this.host.data;
    const b = this.load.body;
    return {
      pos: [at(xpos, 3 * b), at(xpos, 3 * b + 1), at(xpos, 3 * b + 2)] as Vec3,
      quat: [0, 1, 2, 3].map((k) => at(xquat, 4 * b + k)) as QuatWXYZ,
    };
  }
  /** The thing's corners in its own frame. */
  private shape(parts = this.load.parts) {
    const out: Vec3[] = [];
    for (const p of parts)
      for (let i = 0; i + 2 < p.length; i += 3) out.push([at(p, i), at(p, i + 1), at(p, i + 2)]);
    return out;
  }
  private corners(parts?: number[][]) {
    const { pos, quat } = this.object();
    return this.shape(parts).map((p) => {
      const r = rotate(quat, p);
      return [r[0] + pos[0], r[1] + pos[1], r[2] + pos[2]] as Vec3;
    });
  }
  private bottom() {
    return Math.min(...this.corners().map((p) => p[2]));
  }
  private centre(): Vec3 {
    const c = this.corners();
    const mid = (k: 0 | 1 | 2) =>
      (Math.min(...c.map((p) => p[k])) + Math.max(...c.map((p) => p[k]))) / 2;
    return [mid(0), mid(1), mid(2)];
  }

  /** Where the pads should close: its middle, or near its top from above, and never so low that
   * they would push into what it stands on. */
  private pads(pitch: number): Vec3 {
    const c = this.centre();
    const low = this.bottom();
    const least = low + padHalf(pitch) + 0.004;
    const top = 2 * c[2] - low;
    return [c[0], c[1], Math.max(least, pitch === DOWN ? top - 0.03 : c[2])];
  }

  /** How to take hold of it, coming in at this tilt and heading. */
  private take(pitch: number, yaw: number): Hold | undefined {
    const p = this.pads(pitch);
    const width = this.width(yaw, p[2], pitch);
    if (width === undefined) return;
    const shut = this.jawFor(width);
    const open = this.jawFor(width + 0.03);
    const o = rotate(aboutZ(yaw), pointing(pitch, open.back));
    return {
      aim: [p[0] + o[0], p[1] + o[1], p[2] + o[2]],
      width,
      open: open.grip,
      follow: shut.back - open.back,
    };
  }
  /** Where the fingertips are when the thing, held like this, stands on the spot. */
  private above(held: Held, yaw: number): Vec3 {
    const turn = aboutZ(yaw);
    const quat = mul(turn, held.quat);
    const o = rotate(turn, held.offset);
    const p = this.shape().map((v) => rotate(quat, v));
    const mid = (k: 0 | 1) =>
      (Math.min(...p.map((v) => v[k])) + Math.max(...p.map((v) => v[k]))) / 2;
    const low = Math.min(...p.map((v) => v[2]));
    return [
      this.to[0] - mid(0) - o[0],
      this.to[1] - mid(1) - o[1],
      this.to[2] + 0.012 - low - o[2],
    ];
  }
  /** How wide it is between the fingers, where pads with their middle at z close on it. */
  private width(yaw: number, z: number, pitch: number) {
    const half = padHalf(pitch);
    const inBand = this.load.parts.filter((part) => {
      const h = this.corners([part]).map((p) => p[2]);
      return Math.min(...h) < z + half && Math.max(...h) > z - half + 0.005;
    });
    const across = this.corners(inBand).map((p) => rotate(aboutZ(-yaw), p)[0]);
    return across.length ? Math.max(...across) - Math.min(...across) : undefined;
  }
}

/** Wrist turned along the robot, how it carries with the gripper level. */
const SIDE = 1.57;
