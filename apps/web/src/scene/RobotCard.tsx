import { useEffect, useState } from "react";
import { Bot, Check, Crosshair, Flag, Hand, Pause, Play, Square } from "lucide-react";
import {
  advance,
  followManifest,
  jobs,
  physics,
  reset,
  robotRun,
  run,
  stop,
  togglePlay,
} from "./simulator/robots";
import { Failed } from "./Status";

const speeds = [1, 2, 4];

/** Pause, scrub and speed for the run on show, over all its tries. */
function Playback() {
  const { frames, at, playing, speed, set } = robotRun();
  useEffect(() => {
    if (!playing) return;
    let last = performance.now();
    let id = requestAnimationFrame(function tick(now) {
      advance(now - last);
      last = now;
      id = requestAnimationFrame(tick);
    });
    return () => cancelAnimationFrame(id);
  }, [playing]);
  const frame = frames[Math.round(at)];
  if (!frame) return null;
  return (
    <div className="robot-playback" role="group" aria-label="Playback">
      <button aria-label={playing ? "Pause run" : "Play run"} onClick={togglePlay}>
        {playing ? <Pause /> : <Play />}
      </button>
      <input
        type="range"
        aria-label="Run time"
        min={0}
        max={Math.max(1, frames.length - 1)}
        value={Math.round(at)}
        aria-valuetext={`Try ${String(frame.try + 1)}, ${frame.t.toFixed(1)} s`}
        onChange={(event) => set({ at: +event.target.value, playing: false })}
      />
      <button
        aria-label="Speed"
        onClick={() => set({ speed: speeds[(speeds.indexOf(speed) + 1) % speeds.length] ?? 1 })}
      >
        {speed}×
      </button>
    </div>
  );
}

/** Pick a robot, give it a job, see why it failed. Everything here is simulated. */
export function RobotCard({ id }: { id: string }) {
  const [engine, setEngine] = useState<Awaited<ReturnType<typeof physics>>>();
  const state = robotRun();
  useEffect(() => {
    const controller = new AbortController();
    void followManifest(id, controller.signal, (scene) => {
      void physics().then((loaded) => {
        if (controller.signal.aborted) return;
        robotRun.getState().set({ scene });
        setEngine(loaded);
      });
    });
    return () => {
      controller.abort();
      reset();
    };
  }, [id]);
  if (!engine || !state.scene) return null;
  const robots = engine.robots();
  const robot = robots.find((r) => r.name === state.robot) ?? robots[0];
  if (!robot) return null;
  const running = state.phase === "running";
  // Something the agent made loose; without it there is nothing to pick up here.
  const loose = state.scene.objects.some((o) => o.movable && o.parts.length);
  const can = (kind: string) =>
    (robot.jobs as readonly string[]).includes(kind) && (kind !== "pick" || loose);
  const picking = state.job === "pick" && can("pick");
  const ready = !!state.from && !!state.to && (!picking || !!state.object) && !running;
  const result = state.last;
  return (
    <section className="model-agent robot-card" aria-label="Robot">
      <div className="agent-line">
        <Bot />
        Robot
        <small className="simulated">Simulated</small>
      </div>
      <select
        aria-label="Robot"
        value={robot.name}
        disabled={running}
        onChange={(event) =>
          state.set({ robot: event.target.value as typeof robot.name, job: "goto" })
        }
      >
        {robots.map((r) => (
          <option key={r.name} value={r.name}>
            {r.label} · {r.size}
          </option>
        ))}
      </select>
      <div className="robot-jobs" role="radiogroup" aria-label="Job">
        {jobs.map((job) => {
          const able = can(job.kind);
          const why = (robot.jobs as readonly string[]).includes(job.kind)
            ? "Nothing loose here"
            : job.needs;
          return (
            <button
              key={job.kind}
              role="radio"
              aria-checked={able && job.kind === (picking ? "pick" : "goto")}
              disabled={!able || running}
              title={able ? job.label : why}
              onClick={() => {
                if (job.kind !== "walk")
                  state.set({ robot: robot.name, job: job.kind, object: undefined, to: undefined });
              }}
            >
              {job.label}
              {!able && <small>{why}</small>}
            </button>
          );
        })}
      </div>
      <div className="robot-spots">
        <button
          aria-pressed={state.phase === "from"}
          disabled={running}
          onClick={() =>
            state.set({
              robot: robot.name,
              phase: "from",
              from: undefined,
              object: undefined,
              to: undefined,
            })
          }
        >
          <Crosshair />
          Start
          {state.from && <Check />}
        </button>
        {picking && (
          <button
            aria-pressed={state.phase === "object"}
            disabled={running || !state.from}
            onClick={() => state.set({ phase: "object", object: undefined, to: undefined })}
          >
            <Hand />
            Object
            {state.object && <Check />}
          </button>
        )}
        <button
          aria-pressed={state.phase === "to"}
          disabled={running || !state.from || (picking && !state.object)}
          onClick={() => state.set({ phase: "to", to: undefined })}
        >
          <Flag />
          Goal
          {state.to && <Check />}
        </button>
      </div>
      {running ? (
        <button onClick={stop}>
          <Square />
          Stop · {state.t.toFixed(1)} s
        </button>
      ) : (
        <button
          className="primary"
          disabled={!ready}
          onClick={() => {
            state.set({ robot: robot.name, job: picking ? "pick" : "goto" });
            void run();
          }}
        >
          <Play />
          Run
        </button>
      )}
      <Playback />
      {!running && state.snapshot && <button onClick={stop}>Exit playback</button>}
      {state.failed && <Failed />}
      {result && (
        <div className="robot-result" aria-label="Result">
          <div>
            <b>{result.result.ok ? "Done" : "Failed"}</b> {result.result.passed}/
            {result.result.tries} · {result.seconds} s
            {state.previous && (
              <span className="robot-previous">
                {" "}
                · before {state.previous.result.passed}/{state.previous.result.tries}
              </span>
            )}
          </div>
          {state.misses.map((miss, i) => (
            <button key={i} className="robot-miss" onClick={() => state.set({ focus: miss.at })}>
              {miss.why}
            </button>
          ))}
        </div>
      )}
    </section>
  );
}
