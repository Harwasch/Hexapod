import { Quaternion, Vector3 } from "three";
import type { components } from "@twin/contracts";
import type { Element } from "../store";

type Observation = components["schemas"]["DroneObservation"];
export type Frame = Element & { drone: Observation };
export type Log = components["schemas"]["FlightLog"];
export interface Pose {
  position: Vector3;
  rotation: Quaternion;
}
export interface Sample {
  camera: Pose;
  body: Pose;
}
/** A measured position and its time on the drone's own clock. */
export interface Timed extends Sample {
  ms: number;
}
export type Signal = "live" | "stale" | "lost" | "waiting" | "ended";

const validPose = (p: number[] | null) =>
  Array.isArray(p) &&
  p.length === 7 &&
  p.every(Number.isFinite) &&
  Math.max(...p.slice(0, 3).map(Math.abs)) <= 10000 &&
  Math.abs(Math.hypot(...p.slice(3)) - 1) <= 0.001;

export function valid(e: Element, id: string): e is Frame {
  const d = e?.drone;
  if (
    !d ||
    e.id !== "kf:" + id + ":d" + String(d.sequence) ||
    !Number.isSafeInteger(e.version) ||
    e.version < 1 ||
    !["grounded", "takingOff", "flying", "landing", "unknown"].includes(d.flight) ||
    d.leg < 0 ||
    d.leg > 255 ||
    d.sequence < 0 ||
    d.capturedMs < 0 ||
    Number(e.deviceMs) < 0 ||
    !Number.isSafeInteger(d.capturedMs) ||
    !Number.isSafeInteger(e.deviceMs) ||
    !Number.isSafeInteger(d.leg) ||
    !Number.isSafeInteger(d.sequence) ||
    !Number.isFinite(Date.parse(e.createdAt)) ||
    (d.batteryPercent != null &&
      !(Number.isFinite(d.batteryPercent) && d.batteryPercent >= 0 && d.batteryPercent <= 100))
  )
    return false;
  if (d.tracking !== "locked")
    return e.class === "telemetry" && ["weak", "lost", "searching"].includes(d.tracking);
  const k = d.intrinsics;
  const path = d.path ?? [];
  if (
    !Array.isArray(path) ||
    path.length > 20 ||
    !path.every((p, i) => {
      const next = path[i + 1]?.deviceMs ?? Number(e.deviceMs);
      return Number.isSafeInteger(p.deviceMs) && p.deviceMs < next && validPose(p.bodyFromCamera);
    })
  )
    return false;
  const ahead = d.ahead ?? [];
  if (
    !Array.isArray(ahead) ||
    ahead.length > 12 ||
    !ahead.every((p) => p.length === 3 && p.every((v) => Math.abs(v) <= 10000)) ||
    (d.secondsLeft != null && !(d.secondsLeft >= 0 && d.secondsLeft <= 7200))
  )
    return false;
  return (
    e.class === "keyframe" &&
    validPose(e.pose) &&
    validPose(d.bodyFromCamera) &&
    Array.isArray(k) &&
    k.length === 4 &&
    k.every((v, i) => Number.isFinite(v) && (i < 2 ? v >= 0.1 && v <= 10 : v >= 0 && v <= 1))
  );
}

function pose(values: number[]): Pose {
  return {
    position: new Vector3().fromArray(values),
    rotation: new Quaternion().fromArray(values, 3).normalize(),
  };
}
export function sample(e: Frame): Sample | undefined {
  if (!e.drone.bodyFromCamera || e.drone.tracking !== "locked") return;
  const camera = pose(e.pose);
  const body = pose(e.drone.bodyFromCamera);
  body.position.applyQuaternion(camera.rotation).add(camera.position);
  body.rotation.premultiply(camera.rotation);
  return { camera, body };
}

/** Where the phone's guard lets it go next, nearest first. */
export function ahead(e: Frame): Vector3[] {
  if (e.drone.flight !== "flying" || e.drone.tracking !== "locked") return [];
  const camera = pose(e.pose);
  return (e.drone.ahead ?? []).map((p) =>
    new Vector3().fromArray(p).applyQuaternion(camera.rotation).add(camera.position),
  );
}
export function left(e: Frame | undefined) {
  const seconds = e?.drone.flight === "flying" ? e.drone.secondsLeft : undefined;
  if (seconds == null) return;
  return seconds < 60 ? "<1 min left" : `${Math.floor(seconds / 60)} min left`;
}

export function connected(a: Frame, b: Frame) {
  const delta = Number(b.deviceMs) - Number(a.deviceMs);
  const gap = b.drone.capturedMs - a.drone.capturedMs;
  if (
    a.drone.tracking !== "locked" ||
    b.drone.tracking !== "locked" ||
    a.drone.leg !== b.drone.leg ||
    gap <= 0 ||
    delta <= 0
  )
    return false;
  if (b.drone.sequence === a.drone.sequence + 1 && gap <= 2000 && delta <= 2000) return true;
  // Measured positions bridge a lost or late picture. Anything they leave open stays open.
  const path = b.drone.path ?? [];
  const times = [a.deviceMs, ...path.map((p) => p.deviceMs), b.deviceMs].map(Number);
  return path.length > 0 && times.every((ms, i) => i === 0 || ms - Number(times[i - 1]) <= 600);
}

/** Every position measured after `a`, up to and including `b`. */
export function way(a: Frame, b: Frame): Timed[] {
  const first = sample(a);
  const last = sample(b);
  if (!last) return [];
  const end = Number(b.deviceMs);
  const start = Number(a.deviceMs);
  const points: Timed[] = [];
  for (const p of first ? (b.drone.path ?? []) : []) {
    if (!first || p.deviceMs <= start) continue;
    const body = pose(p.bodyFromCamera);
    body.position.applyQuaternion(last.camera.rotation).add(last.camera.position);
    body.rotation.premultiply(last.camera.rotation);
    // The gimbal is only known at both pictures. Turn it evenly and carry it on the body.
    const t = (p.deviceMs - start) / (end - start);
    const arm = mount(first);
    const other = mount(last);
    const rotation = arm.rotation.slerp(other.rotation, t).premultiply(body.rotation);
    const position = arm.position
      .lerp(other.position, t)
      .applyQuaternion(body.rotation)
      .add(body.position);
    points.push({ ms: p.deviceMs, body, camera: { position, rotation } });
  }
  return [...points, { ms: end, ...last }];
}
function mount({ body, camera }: Sample): Pose {
  const back = body.rotation.clone().invert();
  return {
    position: camera.position.clone().sub(body.position).applyQuaternion(back),
    rotation: back.multiply(camera.rotation),
  };
}

export function blend(a: Sample, b: Sample, fraction: number): Sample {
  const t = Number.isFinite(fraction) ? Math.max(0, Math.min(1, fraction)) : 0;
  function mix(x: Pose, y: Pose) {
    return {
      position: x.position.clone().lerp(y.position, t),
      rotation: x.rotation.clone().slerp(y.rotation, t),
    };
  }
  return { camera: mix(a.camera, b.camera), body: mix(a.body, b.body) };
}

/** Server age plus local elapsed time. A replay, retry, or slow response never renews a picture. */
export class Flight {
  frames: Frame[] = [];
  stopped = false;
  private airborneLeg?: number;
  private ageAt = 0;
  private ageMs = Infinity;
  constructor(readonly id: string) {}
  get latest() {
    return this.frames.at(-1);
  }
  get landed() {
    const last = this.latest?.drone;
    return last?.flight === "grounded" && last.leg === this.airborneLeg;
  }
  age(now: number) {
    return this.ageMs + Math.max(0, now - this.ageAt);
  }
  signal(now: number): Signal {
    const d = this.latest?.drone;
    if (this.stopped) return "ended";
    if (!d) return "waiting";
    if (d.tracking === "lost" || this.age(now) >= 8000) return "lost";
    if (this.age(now) >= 3000) return "stale";
    return "live";
  }
  accept(log: Log, started: number, now: number, history: readonly Element[] = []) {
    const server = Date.parse(log.now);
    if (!Number.isFinite(server) || !Array.isArray(log.frames)) return [];
    const added: Frame[] = [];
    // Restore the trail before the incremental window on reload. Never let a
    // cached snapshot outrank the authenticated response or reset its age.
    const first = log.frames[0];
    const older =
      !this.latest && first && valid(first, this.id)
        ? history
            .filter(
              (row) => !row.supersededAt && row.version < first.version && valid(row, this.id),
            )
            .sort((a, b) => a.version - b.version)
            .slice(-4096)
        : [];
    for (const row of [...older, ...log.frames]) {
      if (!valid(row, this.id) || row.drone.capturedMs > server + 1000) continue;
      const prior = this.latest;
      if (
        prior &&
        (row.version <= prior.version ||
          row.drone.sequence <= prior.drone.sequence ||
          row.drone.capturedMs <= prior.drone.capturedMs ||
          row.drone.leg < prior.drone.leg ||
          (row.drone.leg === prior.drone.leg && Number(row.deviceMs) <= Number(prior.deviceMs)))
      )
        continue;
      if (row.drone.flight === "flying" || row.drone.flight === "landing")
        this.airborneLeg = row.drone.leg;
      added.push(row);
      this.frames.push(row);
      this.ageAt = now;
      this.ageMs =
        Math.max(0, server - row.drone.capturedMs, server - Date.parse(row.createdAt)) +
        Math.max(0, now - started);
    }
    if (this.frames.length > 4096) this.frames.splice(0, this.frames.length - 4096);
    if (log.stopped) this.stopped = true;
    return added;
  }
}
