import { create } from "zustand";
import { simulatorObjects, type SimObject } from "./objects";

import type { Manifest } from "./physics/manifest";
import type * as Engine from "./physics";
import type { Frame, Job, Result, Run, RunMessage, SimEvent } from "./physics";
import type { RobotName } from "./physics/robots";
import { sceneBase, sceneHeaders } from "../api";

export type Vec3 = [number, number, number];
export type Miss = SimEvent;
export type { Frame, Result, Run, RunMessage };
type Physics = typeof Engine;

/** Every job the panel knows; a robot without it shows it dimmed with the reason. */
export const jobs = [
  { kind: "goto", label: "Drive to a spot", needs: "" },
  { kind: "pick", label: "Pick up and put away", needs: "Needs an arm" },
  { kind: "walk", label: "Walk a round", needs: "Needs legs" },
] as const;

// Loaded on first use, so a page that never opens Simulator never fetches the engine.
let loading: Promise<Physics | undefined> | undefined;
export function physics() {
  loading ??= import("./physics").catch(() => undefined);
  return loading;
}

const pause = (ms: number, signal: AbortSignal) =>
  new Promise<void>((done) => {
    const timer = setTimeout(done, ms);
    signal.addEventListener("abort", () => {
      clearTimeout(timer);
      done();
    });
  });

/**
 * Follows the place's physics scene from the server (tools/sim). The first read queues its
 * conversion, so `sim_pending` means ask again; the wait grows to 15 s and gives up after about
 * ten minutes. A scene marked pending is usable now and is replaced once its rebuild is done.
 */
export async function followManifest(
  scene: string,
  signal: AbortSignal,
  found: (scene: Manifest) => void,
) {
  for (let ask = 0; ask < 45 && !signal.aborted; ask++) {
    let again = true;
    try {
      const response = await fetch(sceneBase(scene) + "/sim/manifest", {
        signal,
        cache: "no-store",
        headers: sceneHeaders(),
      });
      if (response.ok) {
        const value = (await response.json()) as Partial<Manifest>;
        // A newer server's scene is one this page can't run.
        if (signal.aborted || value.version !== 1 || !value.shell || !value.objects) return;
        found(value as Manifest);
        again = response.headers.get("X-Sim-Pending") === "1";
      } else {
        const problem = (await response.json().catch(() => ({}))) as { code?: string };
        again = problem.code === "sim_pending";
      }
    } catch {
      // Offline for a moment: ask again.
    }
    if (!again) return;
    await pause(Math.min(15_000, 2000 + 1000 * ask), signal);
  }
}

export type Phase = "idle" | "from" | "object" | "to" | "running" | "done";
export type JobKind = Job["kind"];
interface Summary {
  robot: RobotName;
  result: Result;
  seconds: number;
}
interface State {
  phase: Phase;
  robot?: RobotName;
  scene?: Manifest;
  job: JobKind;
  from?: { at: Vec3; yaw: number };
  /** The thing to pick up. */
  object?: string;
  to?: Vec3;
  path: Vec3[];
  misses: Miss[];
  t: number;
  /** Frames recorded so far, over every try, and the one on show. */
  frames: Frame[];
  at: number;
  /** Play moves `at` along; while the run is going it also follows the newest frame. */
  playing: boolean;
  speed: number;
  failed: boolean;
  run?: Run;
  /** Frozen at Run, including through playback. Only the worker resolves collisions. */
  snapshot?: {
    scene: Manifest;
    objects: Map<string, Pick<SimObject, "offset" | "liveOffset" | "hidden">>;
    live?: Set<string>;
  };
  last?: Summary;
  previous?: Summary;
  focus?: Vec3;
  set: (change: Partial<State>) => void;
}
export const robotRun = create<State>((set) => ({
  phase: "idle",
  job: "goto",
  path: [],
  misses: [],
  t: 0,
  frames: [],
  at: 0,
  playing: true,
  speed: 1,
  failed: false,
  set: (change) => set(change),
}));

/** Stage clicks while picking go here instead of selecting an object. */
export function pickSpot(at: Vec3, yaw = 0, object?: string) {
  const { phase, job, scene, set } = robotRun.getState();
  if (phase === "from") set({ from: { at, yaw }, phase: job === "pick" ? "object" : "to" });
  else if (phase === "object") {
    // Bare floor or a scanned wall is nothing to pick up: keep asking.
    if (scene?.objects.some((o) => o.id === object)) set({ object, phase: "to" });
  } else if (phase === "to") set({ to: at, phase: "idle" });
  else return false;
  return true;
}

export async function run(tries = 3) {
  const state = robotRun.getState();
  if (!state.scene || !state.robot || !state.from || !state.to) return;
  if (state.job === "pick" && !state.object) return;
  const objects = simulatorObjects();
  const snapshot = {
    scene: state.scene,
    objects: new Map(
      objects.map(({ id, offset, liveOffset, hidden }) => [id, { offset, liveOffset, hidden }]),
    ),
  };
  state.run?.stop();
  state.set({ snapshot, run: undefined, phase: "running", frames: [], at: 0 });
  const engine = await physics();
  if (robotRun.getState().snapshot !== snapshot) return;
  if (!engine) {
    state.set({ snapshot: undefined, phase: "idle", failed: true });
    return;
  }
  const started = performance.now();
  // A minute or more of driving and reaching: shown at the 4x the speed button then says.
  const speed = state.job === "pick" ? 4 : 1;
  const current = engine.start(
    {
      scene: state.scene,
      objects,
      robot: state.robot,
      job: {
        kind: state.job,
        from: state.from,
        to: state.to,
        tries,
        ...(state.job === "pick" ? { object: state.object } : {}),
      },
    },
    { speed },
  );
  state.set({
    ...{ phase: "running", run: current, misses: [], path: [], t: 0 },
    ...{ frames: [], at: 0, playing: true, speed, failed: false },
  });
  current.subscribe((update) => {
    if (robotRun.getState().run !== current) return;
    if ("frame" in update) {
      const { playing, at, set } = robotRun.getState();
      const frames = current.frames.slice();
      set({
        frames,
        t: update.frame.t,
        at: playing && at >= frames.length - 3 ? frames.length - 1 : at,
      });
    } else if ("ready" in update)
      state.set({
        path: update.ready.path,
        snapshot: { ...snapshot, live: new Set(update.ready.live) },
      });
    else if ("path" in update) robotRun.getState().set({ path: update.path });
    else if ("event" in update && update.event.code !== "done")
      robotRun.getState().set({ misses: [...robotRun.getState().misses, update.event] });
  });
  const result = await current.done.catch(() => undefined);
  const now = robotRun.getState();
  if (now.run !== current) return;
  if (!result) {
    now.set({ phase: "idle", run: undefined, snapshot: undefined, failed: true });
    return;
  }
  now.set({
    phase: "done",
    playing: false,
    misses: result.failures,
    previous: now.last,
    last: {
      robot: state.robot,
      result,
      seconds: Math.round((performance.now() - started) / 100) / 10,
    },
  });
}

export function stop() {
  const { run: current, set } = robotRun.getState();
  current?.stop();
  set({
    run: undefined,
    snapshot: undefined,
    phase: "idle",
    frames: [],
    at: 0,
    path: [],
    misses: [],
  });
}

/** Leaving the place or the view: nothing of this run may show up in another place. */
export function reset() {
  stop();
  robotRun.getState().set({
    ...{ scene: undefined, from: undefined, object: undefined, to: undefined, focus: undefined },
    ...{ last: undefined, previous: undefined, path: [], misses: [] },
    ...{ frames: [], at: 0, t: 0, playing: true, failed: false },
  });
}

/** Frames a second in a recording. */
const RATE = 25;

/** Advance a paused-or-finished run's playback by `ms` of wall time. */
export function advance(ms: number) {
  const { frames, at, speed, playing, phase, set } = robotRun.getState();
  if (!playing || !frames.length) return;
  const end = frames.length - 1;
  const next = Math.min(end, at + (ms / 1000) * RATE * speed);
  set({ at: next, playing: phase === "running" || next < end });
}

export function togglePlay() {
  const { frames, at, playing, phase, set } = robotRun.getState();
  if (playing) set({ playing: false });
  // Play at the end of a finished run starts it over.
  else if (phase !== "running" && at >= frames.length - 1) set({ playing: true, at: 0 });
  else set({ playing: true });
}
