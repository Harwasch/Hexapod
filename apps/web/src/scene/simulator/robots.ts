import type * as T from "three";
import { create } from "zustand";
import { simulatorObjects, type SimObject } from "./objects";

/** The physics engine's surface, as agreed with the robot thread (physics/index.ts). */
export type Vec3 = [number, number, number];
export interface Robot {
  name: string;
  label: string;
  size: string;
  jobs: string[];
}
export interface Miss {
  kind: "bump" | "stuck" | "tipped" | "done";
  code: string;
  why: string;
  at: Vec3;
  t: number;
  try: number;
}
export interface Result {
  ok: boolean;
  tries: number;
  passed: number;
  failures: Miss[];
}
export interface Body {
  id: string;
  pos: Vec3;
  quat: [number, number, number, number];
}
export type Update =
  | { frame: { t: number; try: number; bodies: Body[] } }
  | { event: Miss }
  | { ready: { path: Vec3[]; approximate: string[] } }
  | { result: Result };
export interface Run {
  stop(): void;
  seek(t: number, attempt?: number): void;
  subscribe(cb: (update: Update) => void): () => void;
  done: Promise<Result>;
}
export interface Physics {
  robots(): Robot[];
  robotModel(name: string): T.Group;
  start(
    input: {
      scene: string;
      objects: SimObject[];
      robot: string;
      job: { kind: "goto"; from: { at: Vec3; yaw: number }; to: Vec3; tries: number };
    },
    options?: { speed?: number },
  ): Run;
}

/** Every job the panel knows; a robot without it shows it dimmed with the reason. */
export const jobs = [
  { kind: "goto", label: "Drive to a spot", needs: "" },
  { kind: "pick", label: "Pick up and put away", needs: "Needs an arm" },
  { kind: "walk", label: "Walk a round", needs: "Needs legs" },
] as const;

// The engine lands on the robot thread's branch; until then the card stays hidden.
const engines = import.meta.glob<Physics>("./physics/index.ts", { import: "default" });
let loading: Promise<Physics | undefined> | undefined;
export function physics() {
  const load = Object.values(engines)[0];
  loading ??= load ? load().catch(() => undefined) : Promise.resolve(undefined);
  return loading;
}

export type Phase = "idle" | "from" | "to" | "running" | "done";
interface Summary {
  robot: string;
  result: Result;
  seconds: number;
}
interface State {
  phase: Phase;
  robot?: string;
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

export async function run(scene: string, tries = 3) {
  const state = robotRun.getState();
  const engine = await physics();
  if (!engine || !state.robot || !state.from || !state.to) return;
  state.run?.stop();
  const started = performance.now();
  const current = engine.start({
    scene,
    objects: simulatorObjects(),
    robot: state.robot,
    job: { kind: "goto", from: state.from, to: state.to, tries },
  });
  state.set({ phase: "running", run: current, misses: [], path: [], t: 0 });
  current.subscribe((update) => {
    if ("frame" in update) robotRun.getState().set({ t: update.frame.t });
    else if ("ready" in update) robotRun.getState().set({ path: update.ready.path });
    else if ("event" in update && update.event.kind !== "done")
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
