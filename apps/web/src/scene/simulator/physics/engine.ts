/**
 * One robot doing one job in a scanned place, with MuJoCo. Runs anywhere the WASM module
 * loads (the Worker in the app, Node in tests), one control tick at a time, so the caller
 * decides the pace. Everything it reports is in the scene frame (three.js, Y up).
 */
import type { SimObject } from "../objects";
import { at, quatToScene, toPhysics, toScene, type QuatXYZW, type Vec3 } from "./frame";
import { safe, toMjcf, withSandbox, type Manifest } from "./manifest";
import { Arm, setArm, setMotors, STOWED, type Problem } from "./arm";
import { block, buildGrid, cellOf, free, plan, type Grid } from "./planner";
import { ROBOT_GROUP, robotMjcf, spec, type RobotName, type RobotSpec } from "./robots";

export interface Job {
  kind: "goto" | "pick";
  /** Start, scene frame (Y up). Yaw turns about +Y; 0 faces +X. */
  from: { at: Vec3; yaw?: number };
  /** Where to drive to; for a pick, where to put the thing down (floor, tabletop, shelf). */
  to: Vec3;
  /** The thing to pick up, by id. */
  object?: string;
  /** Simulated seconds before a try counts as stuck. */
  timeout?: number;
  /** Runs with the start nudged a little each time (seeded, so repeatable). */
  tries?: number;
  seed?: number;
}

export interface StartInput {
  scene: Manifest;
  objects?: SimObject[];
  robot: RobotName;
  job: Job;
}

export interface Body {
  id: string;
  pos: Vec3;
  quat: QuatXYZW;
}
export interface Frame {
  t: number;
  try: number;
  bodies: Body[];
}
export type EventKind = "bump" | "stuck" | "tipped" | "done";
/** Why a try ended or what happened, for code; `why` says it in words. */
export type EventCode =
  | "done"
  | "no-route"
  | "goal-blocked"
  | "bump"
  | "cliff"
  | "tipped"
  | "no-progress"
  | "timeout"
  | "gave-up"
  // picking up and putting down
  | "fixed"
  | "too-heavy"
  | "too-wide"
  | "too-flat"
  | "out-of-reach"
  | "arm-blocked"
  | "spot-taken"
  | "slipped"
  | "dropped"
  | "misplaced";
export interface SimEvent {
  kind: EventKind;
  code: EventCode;
  t: number;
  try: number;
  at: Vec3;
  why: string;
}
export interface Result {
  ok: boolean;
  tries: number;
  passed: number;
  failures: SimEvent[];
  /** Planned route of the first try, scene frame. */
  path: Vec3[];
  /** Parts made in the browser because the object changed since the converter ran. */
  approximate: string[];
}

/** The parts of @mujoco/mujoco this uses. The package's generated types are very wide; this
 * pins down what the engine relies on, and the module satisfies it structurally. */
export interface MjModel {
  opt: { timestep: number };
  jnt_qposadr: Int32Array;
  geom_bodyid: Int32Array;
  body_jntadr: Int32Array;
  site(name: string): { id: number };
  body(name: string): { id: number };
  jnt(name: string): { id: number };
  delete(): void;
}
export interface MjData {
  time: number;
  qpos: Float64Array;
  ctrl: Float64Array;
  xpos: Float64Array;
  xquat: Float64Array;
  sensordata: Float64Array;
  site_xpos: Float64Array;
  site_xmat: Float64Array;
  ncon: number;
  contact: {
    get(i: number): { geom1: number; geom2: number; dist: number; delete(): void } | undefined;
    delete(): void;
  };
  delete(): void;
}
export interface Mujoco {
  MjModel: { from_xml_string(xml: string): MjModel };
  MjData: new (m: MjModel) => MjData;
  mj_forward(m: MjModel, d: MjData): void;
  mj_step(m: MjModel, d: MjData): void;
  mj_resetData(m: MjModel, d: MjData): void;
  mj_ray(
    m: MjModel,
    d: MjData,
    pnt: number[],
    vec: number[],
    geomgroup: number[] | null,
    flgStatic: boolean,
    bodyexclude: number,
    geomid: Int32Array,
    normal: null,
  ): number;
}

/** Ray filter: every geom group but the robot's. */
const SCENE_ONLY = [0, 1, 2, 3, 4, 5].map((g) => (g === ROBOT_GROUP ? 0 : 1));
const CONTROL_DT = 0.02; // 50 Hz control
const FRAME_EVERY = 2; // frames at 25 Hz
const BUMP_N = 0.5; // touch force that counts as a bump
const CLIFF_M = 0.06; // cliff sensors read ~0.02 m on the floor

type Mode = { kind: "drive" } | { kind: "back"; until: number } | { kind: "over" };

export class Engine {
  readonly robot: RobotSpec;
  readonly result: Result;
  readonly live: Set<string>;
  private model: MjModel;
  private data: MjData;
  private grid!: Grid;
  private path: [number, number][] = [];
  private bodyIds: { id: string; body: number }[] = [];
  private robotBody: number;
  private try = 0;
  private tick = 0;
  private mode: Mode = { kind: "drive" };
  private bumps = 0;
  private bumping = false;
  private best = Infinity;
  private bestAt = 0;
  private rand: () => number;
  private goal: [number, number];
  private floorZ: number;
  /** Closest it must get to the goal, m. */
  private near = 0.1;
  /** The robot as the planner sees it: as wide as what it carries. */
  private girth: RobotSpec;
  private links: { id: string; body: number }[] = [];
  private arm?: Arm;
  private makeGrid: (hidden: Set<string>, from?: MjData) => Grid;
  private qpos0: Float64Array;
  private disposed = false;

  constructor(
    private mj: Mujoco,
    private input: StartInput,
    private emit: (e: { frame?: Frame; event?: SimEvent; path?: Vec3[] }) => void = () => undefined,
  ) {
    this.robot = spec(input.robot);
    this.girth = this.robot;
    const { manifest, poses, hidden, live } = withSandbox(input.scene, input.objects ?? []);
    this.live = live;
    const start = toPhysics(input.job.from.at);
    this.floorZ = start[2];
    const yaw = input.job.from.yaw ?? 0;
    const parts = robotMjcf(input.robot, start, yaw);
    const xml = toMjcf(manifest, {
      poses,
      hidden,
      extraBodies: parts.body,
      extraActuators: parts.actuators,
      extraSensors: parts.sensors,
      extraAssets: parts.assets,
      extraRest: parts.rest,
      option: parts.option,
    });
    this.model = mj.MjModel.from_xml_string(xml);
    this.data = new mj.MjData(this.model);
    if (parts.links.length) setArm(this.model, this.data, STOWED, 0);
    mj.mj_forward(this.model, this.data);
    this.links = parts.links.map((id) => ({ id: `robot/${id}`, body: this.model.body(id).id }));
    this.qpos0 = Float64Array.from(this.data.qpos);
    this.robotBody = this.model.body("robot").id;
    for (const o of manifest.objects)
      if (o.movable && !hidden.has(o.id))
        this.bodyIds.push({ id: o.id, body: this.model.body(`obj:${safe(o.id)}`).id });
    const goal = toPhysics(input.job.to);
    this.goal = [goal[0], goal[1]];
    const z0 = this.floorZ + this.robot.height + 0.005;
    const geomid = new Int32Array(1);
    const floorAt = (data: MjData) => (x: number, y: number) => {
      const d = mj.mj_ray(
        this.model,
        data,
        [x, y, z0],
        [0, 0, -1],
        SCENE_ONLY,
        true,
        -1,
        geomid,
        null,
      );
      return d < 0 || d > this.robot.height + 0.5 ? NaN : z0 - d;
    };
    this.makeGrid = (gone, data = this.data) =>
      buildGrid(manifest, poses, new Set([...hidden, ...gone]), this.robot, floorAt(data));
    this.grid = this.makeGrid(new Set());
    this.rand = mulberry32(input.job.seed ?? 1);
    if (input.job.kind === "pick") this.arm = this.makeArm(manifest, hidden, goal);
    const first = this.arm ? null : plan(this.grid, this.robot, [start[0], start[1]], this.goal);
    this.result = {
      ok: false,
      tries: input.job.tries ?? 1,
      passed: 0,
      failures: [],
      path: (first ?? []).map(([x, y]) => toScene([x, y, this.floorZ])),
      approximate: manifest.objects.filter((o) => o.approximate).map((o) => o.id),
    };
    this.begin(0);
  }

  get time() {
    return this.data.time;
  }
  /** Which try is running, from 0. */
  get attempt() {
    return this.try;
  }
  get finished() {
    return this.try >= this.result.tries;
  }

  /** Advance one control tick; false once every try is over. */
  step(): boolean {
    if (this.finished) return false;
    const { data } = this;
    const [x, y, yaw, up] = this.pose();
    const t = this.time;
    const timeout = this.input.job.timeout ?? (this.arm ? 400 : 120);
    if (up < Math.cos((35 * Math.PI) / 180)) return this.end("tipped", "tipped", "Tipped over");
    if (t > timeout)
      return this.end("stuck", "timeout", `Out of time after ${Math.round(timeout)} s`);
    if (this.arm?.busy) {
      const next = this.arm.tick(t, CONTROL_DT);
      if (next === true) return this.end("done", "done", "Put it away");
      if ("code" in next) return this.end("stuck", next.code, next.why);
      this.best = Infinity;
      this.bestAt = t;
      return this.turnWheels(next[0], next[1]);
    }
    const lost = this.arm?.lost();
    if (lost) return this.end("stuck", lost.code, lost.why);
    this.arm?.hold();
    const left = Math.hypot(this.goal[0] - x, this.goal[1] - y);
    if (left < this.near && this.mode.kind === "drive") {
      if (!this.arm) return this.end("done", "done", "Reached the spot");
      this.arm.arrived();
      return this.turnWheels(0, 0);
    }
    // Along the route, not as the crow flies: the way round to a door leads away from the goal.
    const togo = this.remaining(x, y);
    if (togo < this.best - 0.05) {
      this.best = togo;
      this.bestAt = t;
    } else if (this.mode.kind === "drive" && t - this.bestAt > 8)
      return this.end("stuck", "no-progress", "Stopped moving for 8 s: wedged or going in circles");

    const s = data.sensordata;
    const touch = at(s, 0);
    const cliff = [at(s, 1), at(s, 2), at(s, 3), at(s, 4)].some((r) => r < 0 || r > CLIFF_M);
    let v = 0,
      w = 0;
    if (this.mode.kind === "back") {
      v = -0.15;
      if (t >= this.mode.until) {
        this.mode = { kind: "drive" };
        if (!this.replan(x, y)) return this.end("stuck", "no-route", "No way around what it hit");
      }
    } else if ((touch > BUMP_N && !this.bumping) || cliff) {
      this.bumps++;
      const ahead: Vec3 = [
        x + Math.cos(yaw) * (this.girth.radius + 0.05),
        y + Math.sin(yaw) * (this.girth.radius + 0.05),
        this.floorZ,
      ];
      this.emit({
        event: {
          kind: "bump",
          code: cliff ? "cliff" : "bump",
          t,
          try: this.try,
          at: toScene(ahead),
          why: cliff ? "Floor drops away ahead" : "Hit something the scan didn't show",
        },
      });
      if (this.bumps > 8)
        return this.end("stuck", "gave-up", "Gave up after bumping into things 8 times");
      block(this.grid, ahead[0], ahead[1], 0.08);
      this.mode = { kind: "back", until: t + 0.8 };
      this.bestAt = t;
    } else {
      [v, w] = this.follow(x, y, yaw);
    }
    this.bumping = touch > BUMP_N;
    return this.turnWheels(v, w);
  }

  private turnWheels(v: number, w: number) {
    const { mj, model, data, robot } = this;
    const r = robot.wheelRadius,
      half = robot.wheelBase / 2;
    data.ctrl[0] = (v - w * half) / r;
    data.ctrl[1] = (v + w * half) / r;
    const n = Math.round(CONTROL_DT / model.opt.timestep);
    for (let k = 0; k < n; k++) mj.mj_step(model, data);
    if (++this.tick % FRAME_EVERY === 0) this.emit({ frame: this.frame() });
    return true;
  }

  /** Run every try to the end, as fast as it goes. */
  runAll() {
    while (this.step());
    return this.result;
  }

  frame(): Frame {
    const xpos = this.data.xpos;
    const xquat = this.data.xquat;
    const body = (id: string, b: number): Body => ({
      id,
      pos: toScene([at(xpos, 3 * b), at(xpos, 3 * b + 1), at(xpos, 3 * b + 2)]),
      quat: quatToScene([
        at(xquat, 4 * b),
        at(xquat, 4 * b + 1),
        at(xquat, 4 * b + 2),
        at(xquat, 4 * b + 3),
      ]),
    });
    return {
      t: this.time,
      try: this.try,
      bodies: [
        body("robot", this.robotBody),
        ...this.links.map((l) => body(l.id, l.body)),
        ...this.bodyIds.map((o) => body(o.id, o.body)),
      ],
    };
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
    this.arm?.dispose();
    this.data.delete();
    this.model.delete();
  }

  private pose(): [number, number, number, number] {
    const b = this.robotBody;
    const p = this.data.xpos;
    const q = this.data.xquat;
    const [w, qx, qy, qz] = [at(q, 4 * b), at(q, 4 * b + 1), at(q, 4 * b + 2), at(q, 4 * b + 3)];
    const yaw = Math.atan2(2 * (w * qz + qx * qy), 1 - 2 * (qy * qy + qz * qz));
    const up = 1 - 2 * (qx * qx + qy * qy); // z of the body's z axis
    return [at(p, 3 * b), at(p, 3 * b + 1), yaw, up];
  }

  /** Follow the path segment by segment: aim a short way ahead on the current segment, never
   * at the next one, so it doesn't cut the corner the route turns around (a door jamb). */
  private follow(x: number, y: number, yaw: number): [number, number] {
    for (
      let next = this.path[1];
      next && Math.hypot(next[0] - x, next[1] - y) < 0.06;
      next = this.path[1]
    )
      this.path.shift();
    let target = this.goal;
    const [a, b] = this.path;
    if (a && b) {
      const dx = b[0] - a[0],
        dy = b[1] - a[1];
      const len = Math.hypot(dx, dy) || 1e-9;
      const along = Math.min(len, Math.max(0, ((x - a[0]) * dx + (y - a[1]) * dy) / len) + 0.15);
      target = [a[0] + (dx * along) / len, a[1] + (dy * along) / len];
    }
    let e = Math.atan2(target[1] - y, target[0] - x) - yaw;
    e = Math.atan2(Math.sin(e), Math.cos(e));
    const r = this.robot;
    // Gentler with something in the gripper: it slides out in a fast turn.
    const turn = this.arm?.loaded ? r.maxTurn / 2 : r.maxTurn;
    const w = Math.max(-turn, Math.min(turn, 3 * e));
    if (Math.abs(e) > 0.5) return [0, w];
    const toGoal = Math.hypot(this.goal[0] - x, this.goal[1] - y);
    const v = r.maxSpeed * (1 - Math.abs(e) / 1.0) * Math.min(1, 0.3 + toGoal);
    return [v, w];
  }

  /** Metres of route left. */
  private remaining(x: number, y: number) {
    let sum = 0;
    let from: [number, number] = [x, y];
    for (const p of this.path.slice(1)) {
      sum += Math.hypot(p[0] - from[0], p[1] - from[1]);
      from = p;
    }
    return sum;
  }

  private replan(x: number, y: number) {
    const p = plan(this.grid, this.girth, [x, y], this.goal);
    if (!p) return false;
    this.path = p;
    this.best = Infinity;
    return true;
  }

  private begin(n: number) {
    this.try = n;
    if (this.finished) return;
    const { mj, model, data } = this;
    mj.mj_resetData(model, data);
    const q = data.qpos;
    q.set(this.qpos0);
    if (n > 0) {
      // Nudge the start: a robot is never put down in exactly the same place.
      const adr = model.jnt_qposadr[model.jnt("robot").id] ?? 0;
      q[adr] = (q[adr] ?? 0) + (this.rand() - 0.5) * 0.04;
      q[adr + 1] = (q[adr + 1] ?? 0) + (this.rand() - 0.5) * 0.04;
      const turn = (this.rand() - 0.5) * 0.1;
      const [w, , , z] = [q[adr + 3] ?? 0, q[adr + 4] ?? 0, q[adr + 5] ?? 0, q[adr + 6] ?? 0];
      const c = Math.cos(turn / 2),
        s = Math.sin(turn / 2);
      q[adr + 3] = w * c - z * s;
      q[adr + 6] = w * s + z * c;
    }
    if (this.links.length) setMotors(data, STOWED, 0);
    mj.mj_forward(model, data);
    // Each try starts from the same resolved poses; bumper blocks from earlier tries are kept, as a
    // real robot would remember them... but its route is planned fresh.
    this.mode = { kind: "drive" };
    this.bumps = 0;
    this.bumping = false;
    this.best = Infinity;
    this.bestAt = 0;
    if (this.arm) {
      if (this.girth !== this.robot) this.grid = this.makeGrid(new Set());
      this.girth = this.robot;
      const problem = this.arm.begin();
      if (problem) this.end("stuck", problem.code, problem.why);
      return;
    }
    const [x, y] = this.pose();
    if (!this.replan(x, y)) {
      const { radius } = this.robot;
      const size = `${Math.round(radius * 200)} cm`;
      const [i, j] = cellOf(this.grid, this.goal[0], this.goal[1]);
      const up = (this.grid.floor[j * this.grid.nx + i] ?? NaN) - this.floorZ;
      if (up > 0.3)
        this.end(
          "stuck",
          "goal-blocked",
          `That spot is ${Math.round(up * 100)} cm up: it can't drive there`,
        );
      else if (!this.goalFree())
        this.end("stuck", "goal-blocked", `That spot is too tight for a ${size} robot`);
      else
        this.end(
          "stuck",
          "no-route",
          `No way through: every gap on the way is narrower than the ${size} robot`,
        );
    }
  }

  private makeArm(manifest: Manifest, hidden: Set<string>, to: Vec3) {
    const id = this.input.job.object ?? "";
    const thing = manifest.objects.find((o) => o.id === id && !hidden.has(id));
    if (!this.links.length || !thing) throw new Error("Nothing to pick up");
    const body = this.model.body(`obj:${safe(id)}`).id;
    return new Arm(
      {
        mj: this.mj,
        model: this.model,
        data: this.data,
        robot: () => this.girth,
        pose: () => this.pose(),
        grid: () => this.grid,
        carry: (radius) => {
          // Read the floor without the load hanging over it.
          const { mj, model } = this;
          const bare = new mj.MjData(model);
          bare.qpos.set(this.data.qpos);
          const joint = model.jnt_qposadr[model.body_jntadr[body] ?? 0] ?? 0;
          bare.qpos[joint + 2] = -100;
          mj.mj_forward(model, bare);
          this.grid = this.makeGrid(new Set([id]), bare);
          bare.delete();
          this.girth = { ...this.robot, radius };
        },
        drive: (spot) => this.drive(spot),
      },
      {
        body,
        movable: thing.movable,
        mass: thing.mass,
        parts: thing.parts,
      },
      to,
    );
  }

  /** Set off for a place to stand, for the arm. */
  private drive(spot: [number, number]): Problem | undefined {
    this.goal = spot;
    this.near = 0.03;
    this.mode = { kind: "drive" };
    this.best = Infinity;
    this.bestAt = this.time;
    const [x, y] = this.pose();
    if (!this.replan(x, y))
      return {
        code: "no-route",
        why: `No way there for a ${Math.round(this.girth.radius * 200)} cm wide robot`,
      };
    if (this.try === 0) this.addPath();
    return;
  }

  /** The drawn route of the first try grows leg by leg. */
  private addPath() {
    this.result.path = [
      ...this.result.path,
      ...this.path.map(([x, y]) => toScene([x, y, this.floorZ])),
    ];
    this.emit({ path: this.result.path });
  }

  private goalFree() {
    const [i, j] = cellOf(this.grid, this.goal[0], this.goal[1]);
    return free(this.grid, this.girth, i, j);
  }

  private end(kind: EventKind, code: EventCode, why: string): boolean {
    const [x, y] = this.pose();
    const event: SimEvent = {
      kind,
      code,
      t: this.time,
      try: this.try,
      at: toScene([x, y, this.floorZ]),
      why,
    };
    this.emit({ frame: this.frame() });
    this.emit({ event });
    if (kind === "done") this.result.passed++;
    else this.result.failures.push(event);
    this.result.ok = this.result.passed === this.result.tries;
    this.begin(this.try + 1);
    return !this.finished;
  }
}

function mulberry32(seed: number) {
  let a = seed >>> 0;
  return () => {
    a = (a + 0x6d2b79f5) >>> 0;
    let t = a;
    t = Math.imul(t ^ (t >>> 15), t | 1);
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61);
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
