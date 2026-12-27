/// <reference lib="webworker" />
/**
 * Runs the physics off the page's thread. One run per worker; `index.ts` makes a new worker
 * for each start and ends it on stop.
 */
import wasmUrl from "@mujoco/mujoco/mujoco.wasm?url";
import { Engine, type StartInput } from "./engine";
import { loadMujoco } from "./mujoco";
import type { ToWorker, FromWorker } from "./protocol";

const post = (m: FromWorker) => (self as unknown as DedicatedWorkerGlobalScope).postMessage(m);
let stopped = false;

self.onmessage = async (e: MessageEvent<ToWorker>) => {
  const msg = e.data;
  if (msg.type === "stop") {
    stopped = true;
    return;
  }
  try {
    await run(msg.input, msg.speed);
  } catch (err) {
    post({ type: "error", message: err instanceof Error ? err.message : String(err) });
  }
};

async function run(input: StartInput, speed: number) {
  const t0 = performance.now();
  const mj = await loadMujoco(wasmUrl);
  const engine = new Engine(mj, input, (m) => {
    if (m.frame) post({ type: "frame", frame: m.frame });
    if (m.path) post({ type: "path", path: m.path });
    if (m.event) post({ type: "event", event: m.event });
  });
  post({
    type: "ready",
    path: engine.result.path,
    approximate: engine.result.approximate,
    live: [...engine.live],
    loadSeconds: (performance.now() - t0) / 1000,
  });
  // Keep simulated time level with wall time x speed; each new try restarts the clock.
  let wall0 = performance.now();
  let lastTry = 0;
  let simAtTry = 0;
  while (!stopped && !engine.finished) {
    const batchStart = performance.now();
    while (!stopped && !engine.finished && performance.now() - batchStart < 12) {
      const t = engine.time;
      const tr = engine.attempt;
      if (tr !== lastTry) {
        lastTry = tr;
        simAtTry = t;
        wall0 = performance.now();
      }
      if (Number.isFinite(speed) && t - simAtTry > ((performance.now() - wall0) / 1000) * speed)
        break;
      engine.step();
    }
    // Yield so a stop message can land; wait until wall time catches up.
    await new Promise((r) => setTimeout(r, Number.isFinite(speed) ? 4 : 0));
  }
  post({ type: "result", result: engine.result, stopped });
  engine.dispose();
}
