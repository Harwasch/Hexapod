import { useEffect, useState } from "react";
import { Bot, Crosshair, Flag, Play, Square } from "lucide-react";
import { jobs, physics, robotRun, run, stop, type Physics, type Vec3 } from "./simulator/robots";

function where(at?: Vec3) {
  return at ? at.map((n) => n.toFixed(1)).join(", ") : "";
}

/** Pick a robot, give it a job, see why it failed. Everything here is simulated. */
export function RobotCard({ id }: { id: string }) {
  const [engine, setEngine] = useState<Physics>();
  useEffect(() => {
    let live = true;
    void physics().then((loaded) => live && setEngine(loaded));
    return () => {
      live = false;
      stop();
    };
  }, []);
  const state = robotRun();
  if (!engine) return null;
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
        onChange={(event) => state.set({ robot: event.target.value })}
      >
        {robots.map((r) => (
          <option key={r.name} value={r.name}>
            {r.label} · {r.size}
          </option>
        ))}
      </select>
      <div className="robot-jobs" role="radiogroup" aria-label="Job">
        {jobs.map((job) => {
          const can = robot.jobs.includes(job.kind);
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
          {state.from ? where(state.from.at) : "Start"}
        </button>
        <button
          aria-pressed={state.phase === "to"}
          disabled={running || !state.from}
          onClick={() => state.set({ phase: "to", to: undefined })}
        >
          <Flag />
          {state.to ? where(state.to) : "Goal"}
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
            void run(id);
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
