/**
 * One robot doing one job in a scanned place, with MuJoCo. Runs anywhere the WASM module
 * loads (the Worker in the app, Node in tests), one control tick at a time, so the caller
 * decides the pace. Everything it reports is in the scene frame (three.js, Y up).
 */
import type { SimObject } from "../objects";
import { at, quatToScene, toPhysics, toScene, type QuatXYZW, type Vec3 } from "./frame";
import { safe, toMjcf, withSandbox, type Manifest } from "./manifest";
import { block, buildGrid, cellOf, free, plan, type Grid } from "./planner";
import { ROBOT_GROUP, robotMjcf, spec, type RobotName, type RobotSpec } from "./robots";

export interface Job {
  kind: "goto";
  /** Start, scene frame (Y up). Yaw turns about +Y; 0 faces +X. */
  from: { at: Vec3; yaw?: number };
  to: Vec3;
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
  | "gave-up";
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
  private qpos0: Float64Array;
  private disposed = false;

  constructor(
    private mj: Mujoco,
    private input: StartInput,
    private emit: (e: { frame?: Frame; event?: SimEvent }) => void = () => undefined,
  ) {
    this.robot = spec(input.robot);
    const { manifest, poses, hidden } = withSandbox(input.scene, input.objects ?? []);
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
    });
    this.model = mj.MjModel.from_xml_string(xml);
    this.data = new mj.MjData(this.model);
    mj.mj_forward(this.model, this.data);
    this.qpos0 = Float64Array.from(this.data.qpos);
    this.robotBody = this.model.body("robot").id;
    for (const o of manifest.objects)
      if (o.movable && !hidden.has(o.id))
        this.bodyIds.push({ id: o.id, body: this.model.body(`obj:${safe(o.id)}`).id });
    const goal = toPhysics(input.job.to);
    this.goal = [goal[0], goal[1]];
    const z0 = this.floorZ + this.robot.height + 0.005;
    const geomid = new Int32Array(1);
    this.grid = buildGrid(manifest, poses, hidden, this.robot, (x, y) => {
      const d = mj.mj_ray(
        this.model,
        this.data,
        [x, y, z0],
        [0, 0, -1],
        SCENE_ONLY,
        true,
        -1,
        geomid,
        null,
      );
      return d < 0 || d > this.robot.height + 0.5 ? NaN : z0 - d;
    });
    this.rand = mulberry32(input.job.seed ?? 1);
    const first = plan(this.grid, this.robot, [start[0], start[1]], this.goal);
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
    const { mj, model, data, robot } = this;
    const [x, y, yaw, up] = this.pose();
    const t = this.time;
    const timeout = this.input.job.timeout ?? 120;
    if (up < Math.cos((35 * Math.PI) / 180)) return this.end("tipped", "tipped", "Tipped over");
    const left = Math.hypot(this.goal[0] - x, this.goal[1] - y);
    if (left < 0.1) return this.end("done", "done", "Reached the spot");
    if (t > timeout)
      return this.end("stuck", "timeout", `Out of time after ${Math.round(timeout)} s`);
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
        x + Math.cos(yaw) * (robot.radius + 0.05),
        y + Math.sin(yaw) * (robot.radius + 0.05),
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
      bodies: [body("robot", this.robotBody), ...this.bodyIds.map((o) => body(o.id, o.body))],
    };
  }

  dispose() {
    if (this.disposed) return;
    this.disposed = true;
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
    const w = Math.max(-r.maxTurn, Math.min(r.maxTurn, 3 * e));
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
    const p = plan(this.grid, this.robot, [x, y], this.goal);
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
    mj.mj_forward(model, data);
    // Each try starts from the scan as built; bumper blocks from earlier tries are kept, as a
    // real robot would remember them... but its route is planned fresh.
    this.mode = { kind: "drive" };
    this.bumps = 0;
    this.bumping = false;
    this.best = Infinity;
    this.bestAt = 0;
    const [x, y] = this.pose();
    if (!this.replan(x, y)) {
      const { radius } = this.robot;
      const size = `${Math.round(radius * 200)} cm`;
      if (!this.goalFree())
        this.end("stuck", "goal-blocked", `That spot is too tight for a ${size} robot`);
      else
        this.end(
          "stuck",
          "no-route",
          `No way through: every gap on the way is narrower than the ${size} robot`,
        );
    }
  }

  private goalFree() {
    const [i, j] = cellOf(this.grid, this.goal[0], this.goal[1]);
    return free(this.grid, this.robot, i, j);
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
