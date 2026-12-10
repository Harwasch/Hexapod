/**
 * timeline.json: every rendered frame's sim time, cameras (both crops), robot pose, feet,
 * pull state and counters, in Blender coordinates; plus the chapters and the pull events.
 */
import { restoration } from "../../../../apps/web/src/lab/usecases/restoration";
import { SUN_DIR } from "../../../../apps/web/src/lab/world/atmosphere";
import { clamp } from "../../../../apps/web/src/lab/world/noise";
import {
  type Plan,
  PULL_SECONDS,
  pulledBy,
  roverAt,
  type RoverState,
} from "../../../../apps/web/src/lab/world/plan";
import { ARM, FOOT_R, HEX, MAST, P, TRIPOD } from "../../../../apps/web/src/lab/world/rover";
import { SWATH_ACRES } from "../../../../apps/web/src/lab/world/terrain";
import { type Cam, Cameras, CROPS, type Crop } from "./camera";
import { quatToBlender, round, roundVec, toBlender } from "./coords";
import { type RobotPose, robotAt } from "./robot";
import { rotate, type V } from "./quat";
import {
  CHAPTERS,
  type ChapterName,
  CHASE_PULL_RATE,
  CHASE_WALK_RATE,
  chaseClock,
  chaseEnd,
  FPS,
  overviewClock,
  OVERVIEW_RATE,
} from "./schedule";

/** Blender cameras use sensor fit VERTICAL with this sensor height; lens follows the fov. */
export const SENSOR_HEIGHT_MM = 24;
const lensOf = (fov: number) => SENSOR_HEIGHT_MM / 2 / Math.tan((fov * Math.PI) / 360);

const bv = (v: V, places = 4) => roundVec(toBlender(v.x, v.y, v.z), places);

/** The acres counter as the engine computes and prints it (story.ts). */
export function acresAt(covered: number, maxCovered: number) {
  const acres = clamp(covered / maxCovered) * SWATH_ACRES;
  return { acres, label: acres < 0.095 ? acres.toFixed(2) : acres.toFixed(1) };
}

export interface FrameSpec {
  chapter: ChapterName;
  /** Frame within the chapter, and u (0..1, 1 on its last frame; 0 on a hold's frame). */
  local: number;
  u: number;
  t: number;
}

/** The film's clock: every frame's chapter, u and sim time. */
export function frameSpecs(plan: Plan): FrameSpec[] {
  const out: FrameSpec[] = [];
  const end = chaseEnd(plan);
  for (const c of CHAPTERS) {
    const n = c.frames;
    const us = Array.from({ length: n }, (_, k) =>
      c.hold ? (c.name === "map" ? 1 : 0) : (k + 1) / n,
    );
    let times: number[];
    if (c.name === "opening" || c.name === "descent") times = us.map(() => 0);
    else if (c.name === "chase") times = chaseClock(plan, n).times;
    else if (c.name === "overview") times = overviewClock(plan, n, end).times;
    else times = us.map(() => plan.duration);
    us.forEach((u, k) => out.push({ chapter: c.name, local: k, u, t: times[k] ?? 0 }));
  }
  return out;
}

function cam(c: Cam) {
  return {
    pos: bv(c.pos),
    look: bv(c.look),
    fov: round(c.fov),
    lens: round(lensOf(c.fov)),
  };
}

function robotJson(r: RobotPose) {
  const q = r.bodyQuat;
  const bq = quatToBlender(q.x, q.y, q.z, q.w);
  // Pitch (nose up +) and roll (left side up +) of the body, Blender frame: x fwd, y left, z up.
  const fwd = rotate(q, { x: 1, y: 0, z: 0 });
  const left = rotate(q, { x: 0, y: 0, z: -1 });
  return {
    root: bv(r.root),
    heading: round(r.heading),
    body: {
      pos: bv(r.bodyPos),
      quat: roundVec(bq, 6),
      pitch: round(Math.asin(clamp(fwd.y, -1, 1))),
      roll: round(Math.asin(clamp(left.y, -1, 1))),
    },
    gait: {
      phase: round(r.gait.phase),
      standing: r.gait.standing,
      envelope: round(r.gait.envelope),
      walking: r.gait.walking,
    },
    feet: r.feet.map((f) => ({ pos: bv(f.pos), planted: f.stance, hold: f.hold })),
    pull: r.rover.pull ? { plant: r.rover.pull.target, phase: round(r.rover.pull.phase) } : null,
  };
}

export function buildTimeline(plan: Plan) {
  const specs = frameSpecs(plan);
  const endT = chaseEnd(plan);
  const endState = roverAt(plan, endT, {} as RoverState);
  const cams = new Cameras(endState);
  const maxCovered = roverAt(plan, plan.duration, {} as RoverState).covered;

  const chapters: {
    name: ChapterName;
    start: number;
    frames: number;
    hold: boolean;
    seconds: number;
    source?: number;
  }[] = [];
  let start = 0;
  for (const c of CHAPTERS) {
    const entry = {
      name: c.name,
      start,
      frames: c.frames,
      hold: c.hold,
      seconds: round(c.seconds, 4),
    };
    // The map is the overview's last frame, held: nothing new to render.
    chapters.push(c.name === "map" ? { ...entry, source: start - 1 } : entry);
    start += c.frames;
  }

  const frames = specs.map((s, f) => {
    const pose = robotAt(plan, s.t);
    const rover = pose.rover;
    const camFor = (crop: Crop): Cam => {
      switch (s.chapter) {
        case "opening":
          return cams.opening(rover, crop);
        case "descent":
          return cams.descent(s.u, rover, crop);
        case "chase":
          return cams.chase(s.u, rover, crop);
        case "overview":
        case "map":
          return cams.overview(s.chapter === "map" ? 1 : s.u, rover, endState, crop);
        case "end":
          return cams.end(s.u, rover, crop);
      }
    };
    const { acres, label } = acresAt(rover.covered, maxCovered);
    return {
      f,
      chapter: s.chapter,
      u: round(s.u, 6),
      t: round(s.t, 4),
      camera: { wide: cam(camFor("wide")), tall: cam(camFor("tall")) },
      robot: robotJson(pose),
      pulled: pulledBy(plan, s.t),
      acres: round(acres, 4),
      acresLabel: label,
    };
  });

  // Global frame (fractional) of a sim time, from the frames' own clock (monotonic from the
  // chase on).
  const firstMoving = chapters.find((c) => c.name === "chase")?.start ?? 0;
  const frameOf = (t: number): number => {
    for (let f = firstMoving; f < specs.length; f++) {
      const b = specs[f]?.t ?? 0;
      if (b >= t) {
        const a = f === firstMoving ? 0 : (specs[f - 1]?.t ?? 0);
        const fa = f === firstMoving ? firstMoving - 1 : f - 1;
        return round(b > a ? fa + (t - a) / (b - a) : f, 3);
      }
    }
    return specs.length - 1;
  };
  const marks = Object.entries(P) as [keyof typeof P, number][];
  const pulls = plan.segments
    .filter((s) => s.kind === "pull")
    .map((s) => {
      const at = (phase: number) => s.t0 + phase * PULL_SECONDS;
      return {
        plant: s.target,
        row: s.row,
        sim: { start: round(s.t0, 4), end: round(s.t1, 4) },
        reachStart: frameOf(s.t0),
        grip: frameOf(at(P.grip)),
        lift: frameOf(at(P.lifted)),
        drop: frameOf(at(P.release)),
        end: frameOf(s.t1),
        marks: Object.fromEntries(marks.map(([k, v]) => [k, frameOf(at(v))])),
      };
    });

  const sun = toBlender(SUN_DIR.x, SUN_DIR.y, SUN_DIR.z);
  const ov = overviewClock(plan, CHAPTERS.find((c) => c.name === "overview")?.frames ?? 0, endT);
  const chase = chaseClock(plan, CHAPTERS.find((c) => c.name === "chase")?.frames ?? 0);
  const hip = (h: readonly number[]) => roundVec(toBlender(h[0] ?? 0, h[1] ?? 0, h[2] ?? 0));

  return {
    version: 1,
    fps: FPS,
    units: "m",
    frame: "blender (x, -z, y) of the engine's (x, y, z); +x east, +y north, +z up",
    source: "apps/web/src/lab (plan.ts makePlan, rover.ts gaitAt, rig.ts Rig, restoration.ts)",
    crops: CROPS,
    sensor: { fit: "VERTICAL", heightMm: SENSOR_HEIGHT_MM },
    sun: {
      // Unit vector from the ground toward the sun (a Blender sun lamp points the other way).
      toSun: roundVec(sun, 6),
      elevationDeg: round((Math.asin(sun[2]) * 180) / Math.PI, 3),
      azimuthDeg: round(((Math.atan2(sun[0], sun[1]) * 180) / Math.PI + 360) % 360, 3),
      color: [1.0, 0.68, 0.4],
    },
    chapters,
    totals: {
      frames: frames.length,
      renderedPerCrop: chapters
        .filter((c) => c.source === undefined)
        .reduce((n, c) => n + c.frames, 0),
      pulled: pulledBy(plan, plan.duration),
      acres: round(SWATH_ACRES, 4),
      acresLabel: restoration.counters.find((c) => c.key === "acres")?.final ?? "3.2",
      simDuration: round(plan.duration, 3),
    },
    clock: {
      chase: {
        endSim: round(endT, 4),
        walkRate: round(CHASE_WALK_RATE * chase.scale, 4),
        pullRate: round(CHASE_PULL_RATE * chase.scale, 4),
      },
      overview: { ...OVERVIEW_RATE, peakRowsPerSecond: round(ov.peak, 4) },
    },
    robot: {
      note: "body frame: x forward, y left, z up; root on the ground under the body's centre",
      hips: HEX.hips.map(hip),
      nominalFeet: HEX.feet.map(([x, z]) => hip([x, 0, z])),
      tripod: TRIPOD,
      dims: {
        length: HEX.length,
        width: HEX.width,
        thickness: HEX.thickness,
        center: HEX.center,
        coxa: HEX.coxa,
        femur: HEX.femur,
        tibia: HEX.tibia,
        footRadius: FOOT_R,
      },
      arm: ARM,
      mast: { pos: hip([MAST.x, MAST.head, MAST.z]) },
      pullSeconds: PULL_SECONDS,
      pullPhases: P,
    },
    pulls,
    frames,
  };
}
