/**
 * Robot physics for the Simulator view. Start a run with the place's physics scene, the
 * sandbox objects as they are now, a robot and a job; watch it with subscribe; scrub with seek.
 *
 *   const run = start({ scene, objects: simulatorObjects(), robot: "floor-cleaner",
 *                       job: { kind: "goto", from: { at: [0, 0, 0] }, to: [2, 0, -1] } });
 *   const off = run.subscribe((m) => m.frame && place(m.frame.bodies));
 *   const result = await run.done;
 *
 * Positions are in the scene frame (three.js, Y up, metres). Everything a run shows is
 * simulated, so the view labels it as such.
 */
import type { Vec3 } from "./frame";
import type { Frame, Result, SimEvent, StartInput } from "./engine";
import type { FromWorker, ToWorker } from "./protocol";

export type { Frame, Result, SimEvent, StartInput } from "./engine";
export type { Job } from "./engine";
export { robotModel, robots, type RobotName } from "./robots";
export type { EventCode } from "./engine";

export type RunMessage =
  | { frame: Frame; seek?: boolean }
  | { path: Vec3[] }
  | { event: SimEvent }
  | { ready: { path: Vec3[]; approximate: string[]; live: string[]; loadSeconds: number } }
  | { result: Result }
  | { error: string };

export interface Run {
  stop(): void;
  /** Show the recorded state at simulated time t of the current (or given) try. */
  seek(t: number, attempt?: number): Frame | undefined;
  subscribe(cb: (m: RunMessage) => void): () => void;
  /** Resolves when every try is over, or the run is stopped. */
  done: Promise<Result>;
  /** Set once done. */
  result?: Result;
  /** Every frame so far, for scrubbing. */
  frames: Frame[];
  events: SimEvent[];
}

export interface StartOptions {
  /** Simulated seconds per wall second; Infinity runs as fast as it can. Default 1. */
  speed?: number;
  /** For tests and other hosts: how to make the worker. */
  worker?: () => Worker;
}

export function start(input: StartInput, options: StartOptions = {}): Run {
  const worker =
    options.worker?.() ??
    new Worker(new URL("./sim.worker.ts", import.meta.url), { type: "module" });
  const listeners = new Set<(m: RunMessage) => void>();
  const send = (m: RunMessage) => listeners.forEach((cb) => cb(m));
  let resolve!: (r: Result) => void;
  let reject!: (e: Error) => void;
  const run: Run = {
    frames: [],
    events: [],
    done: new Promise<Result>((a, b) => {
      resolve = a;
      reject = b;
    }),
    stop() {
      worker.postMessage({ type: "stop" } satisfies ToWorker);
    },
    seek(t, attempt) {
      const tr = attempt ?? run.frames.at(-1)?.try ?? 0;
      let best: Frame | undefined;
      for (const f of run.frames) if (f.try === tr && f.t <= t + 1e-9) best = f;
      best ??= run.frames.find((f) => f.try === tr);
      if (best) send({ frame: best, seek: true });
      return best;
    },
    subscribe(cb) {
      listeners.add(cb);
      return () => listeners.delete(cb);
    },
  };
  worker.onmessage = (e: MessageEvent<FromWorker>) => {
    const m = e.data;
    if (m.type === "frame") {
      run.frames.push(m.frame);
      send({ frame: m.frame });
    } else if (m.type === "path") {
      send({ path: m.path });
    } else if (m.type === "event") {
      run.events.push(m.event);
      send({ event: m.event });
    } else if (m.type === "ready") {
      send({
        ready: {
          path: m.path,
          approximate: m.approximate,
          live: m.live,
          loadSeconds: m.loadSeconds,
        },
      });
    } else if (m.type === "result") {
      run.result = m.result;
      send({ result: m.result });
      worker.terminate();
      resolve(m.result);
    } else {
      send({ error: m.message });
      worker.terminate();
      reject(new Error(m.message));
    }
  };
  worker.onerror = (e) => {
    send({ error: e.message });
    worker.terminate();
    reject(new Error(e.message));
  };
  worker.postMessage({ type: "start", input, speed: options.speed ?? 1 } satisfies ToWorker);
  return run;
}
