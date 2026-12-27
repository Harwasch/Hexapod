import { create } from "zustand";
import { simulatorObjects } from "./objects";

import type { Manifest } from "./physics/manifest";
import type * as Engine from "./physics";
import type { Frame, Result, Run, RunMessage, SimEvent } from "./physics";
import type { RobotName } from "./physics/robots";
import { read, sceneBase } from "../api";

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

/** The place's physics scene from the converter (tools/sim); none yet means no robot card. */
export function manifest(scene: string, signal: AbortSignal) {
  return read<Manifest>(sceneBase(scene) + "/sim/manifest", signal).catch(() => undefined);
}

export type Phase = "idle" | "from" | "to" | "running" | "done";
interface Summary {
  robot: RobotName;
  result: Result;
  seconds: number;
}
interface State {
  phase: Phase;
  robot?: RobotName;
  scene?: Manifest;
  from?: { at: Vec3; yaw: number };
  to?: Vec3;
  path: Vec3[];
  misses: Miss[];
  t: number;
  run?: Run;
  last?: Summary;
  previous?: Summary;
  focus?: Vec3;
  set: (change: Partial<State>) => void;
}
export const robotRun = create<State>((set) => ({
  phase: "idle",
  path: [],
  misses: [],
  t: 0,
  set: (change) => set(change),
}));

/** Stage clicks while picking go here instead of selecting an object. */
export function pickSpot(at: Vec3, yaw = 0) {
  const { phase, set } = robotRun.getState();
  if (phase === "from") set({ from: { at, yaw }, phase: "to" });
  else if (phase === "to") set({ to: at, phase: "idle" });
  else return false;
  return true;
}

export async function run(tries = 3) {
  const state = robotRun.getState();
  const engine = await physics();
  if (!engine || !state.scene || !state.robot || !state.from || !state.to) return;
  state.run?.stop();
  const started = performance.now();
  const current = engine.start({
    scene: state.scene,
    objects: simulatorObjects(),
    robot: state.robot,
    job: { kind: "goto", from: state.from, to: state.to, tries },
  });
  state.set({ phase: "running", run: current, misses: [], path: [], t: 0 });
  current.subscribe((update) => {
    if ("frame" in update) robotRun.getState().set({ t: update.frame.t });
    else if ("ready" in update) robotRun.getState().set({ path: update.ready.path });
    else if ("event" in update && update.event.code !== "done")
      robotRun.getState().set({ misses: [...robotRun.getState().misses, update.event] });
  });
  const result = await current.done.catch(() => undefined);
  const now = robotRun.getState();
  if (now.run !== current || !result) return;
  now.set({
    phase: "done",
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
  set({ run: undefined, phase: "idle" });
}
