import { useEffect, useState } from "react";
import { Bot, Check, Crosshair, Flag, Play, Square } from "lucide-react";
import { jobs, manifest, physics, robotRun, run, stop } from "./simulator/robots";

/** Pick a robot, give it a job, see why it failed. Everything here is simulated. */
export function RobotCard({ id }: { id: string }) {
  const [engine, setEngine] = useState<Awaited<ReturnType<typeof physics>>>();
  const state = robotRun();
  useEffect(() => {
    const controller = new AbortController();
    void manifest(id, controller.signal).then(async (scene) => {
      if (!scene || controller.signal.aborted) return;
      const loaded = await physics();
      if (controller.signal.aborted) return;
      robotRun.getState().set({ scene });
      setEngine(loaded);
    });
    return () => {
      controller.abort();
      stop();
      robotRun.getState().set({ scene: undefined });
    };
  }, [id]);
  if (!engine || !state.scene) return null;
  const robots = engine.robots();
  const robot = robots.find((r) => r.name === state.robot) ?? robots[0];
  if (!robot) return null;
  const running = state.phase === "running";
  const ready = !!state.from && !!state.to && !running;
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
        onChange={(event) => state.set({ robot: event.target.value as typeof robot.name })}
      >
        {robots.map((r) => (
          <option key={r.name} value={r.name}>
            {r.label} · {r.size}
          </option>
        ))}
      </select>
      <div className="robot-jobs" role="radiogroup" aria-label="Job">
        {jobs.map((job) => {
          const can = (robot.jobs as readonly string[]).includes(job.kind);
          return (
            <button
              key={job.kind}
              role="radio"
              aria-checked={can && job.kind === "goto"}
              disabled={!can || running}
              title={can ? job.label : job.needs}
            >
              {job.label}
              {!can && <small>{job.needs}</small>}
            </button>
          );
        })}
      </div>
      <div className="robot-spots">
        <button
          aria-pressed={state.phase === "from"}
          disabled={running}
          onClick={() =>
            state.set({ robot: robot.name, phase: "from", from: undefined, to: undefined })
          }
        >
          <Crosshair />
          Start
          {state.from && <Check />}
        </button>
        <button
          aria-pressed={state.phase === "to"}
          disabled={running || !state.from}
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
            state.set({ robot: robot.name });
            void run();
          }}
        >
          <Play />
          Run
        </button>
      )}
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
