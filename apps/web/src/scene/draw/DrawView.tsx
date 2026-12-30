import { useLayoutEffect, useRef, useState } from "react";
import { CameraOff, ThumbsDown, ThumbsUp } from "lucide-react";
import { Spinner } from "../Status";
import { names } from "./api";
import type { DrawCamera } from "./camera";
import { History, Picture } from "./Picture";
import { useDraw } from "./useDraw";
import "./draw.css";

export function DrawView({
  place,
  view,
  active = true,
  resume,
}: {
  active?: boolean;
  resume?: () => void;
  place: string;
  view: DrawCamera;
}) {
  const draw = useDraw(place);
  const { status, camera, result, progress, problem, model, back } = draw;
  const [painted, setPainted] = useState<string>();
  const [attempt, setAttempt] = useState(0);
  const start = useRef<HTMLButtonElement>(null);
  const id = result?.id;
  const initial = useRef(true);
  useLayoutEffect(() => {
    if (!status || !initial.current) return;
    initial.current = false;
    if (progress && !active) resume?.();
  }, [status, active, progress, resume]);
  const enabled = !!status && active;
  useLayoutEffect(() => {
    if (!enabled || !camera) return;
    if (!id) return view.show(camera);
    const release = view.show(camera, back, () => setPainted(id));
    return () => {
      release();
      setPainted(undefined);
    };
  }, [view, camera, id, back, enabled]);

  if (!status) return null;
  if (!active) return <span hidden className="draw-available" />;
  return (
    <>
      {result && painted === id && (
        <Picture
          key={result.id + ":" + String(attempt)}
          job={result}
          retry={() => setAttempt((n) => n + 1)}
        />
      )}
      <section className="draw-bar" aria-label="Draw this view">
        {!progress && !result && (!problem || problem === "Daily limit reached") && (
          <div className="segments" role="group" aria-label="Model">
            {status.models.map((key) => (
              <button key={key} aria-pressed={key === model} onClick={() => draw.choose(key)}>
                {names[key]}
              </button>
            ))}
          </div>
        )}
        {!!result?.unconfirmedAssets && (
          <span role="alert">
            {result.unconfirmedAssets} {result.unconfirmedAssets === 1 ? "deletion" : "deletions"}{" "}
            unconfirmed
          </span>
        )}
        {problem ? (
          <div role="alert">
            {problem}
            <button onClick={draw.retry}>Retry</button>
            {problem !== "Daily limit reached" && <button onClick={back}>Back to 3D</button>}
          </div>
        ) : progress ? (
          <div role="status">
            <Spinner />
            {progress.charAt(0).toUpperCase() + progress.slice(1)}
          </div>
        ) : result ? (
          <>
            <div className="segments" role="group" aria-label={names[result.model]}>
              <button
                disabled={draw.saving}
                aria-pressed={result.score === "good"}
                onClick={() => draw.score("good")}
              >
                <ThumbsUp />
                Good
              </button>
              <button
                disabled={draw.saving}
                aria-pressed={result.score === "bad"}
                onClick={() => draw.score("bad")}
              >
                <ThumbsDown />
                Bad
              </button>
            </div>
            <button
              className="primary"
              onClick={() => {
                back();
                requestAnimationFrame(() => start.current?.focus());
              }}
            >
              Back to 3D
            </button>
          </>
        ) : (
          <>
            {status.sensors.length > 0 && (
              <label className="draw-sensor" data-active={!!draw.sensor}>
                <CameraOff aria-hidden />
                <select
                  aria-label="Hidden camera"
                  value={draw.sensor}
                  onChange={(e) => draw.setSensor(e.target.value)}
                >
                  <option value="">Hidden camera</option>
                  {status.sensors.map((s) => (
                    <option key={s.id} value={s.id}>
                      {s.name}
                      {s.simulated ? " · Simulated" : ""}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <button
              className="primary"
              ref={start}
              disabled={draw.saving}
              onClick={() => draw.start(view.capture())}
            >
              Draw this view
            </button>
          </>
        )}
        <History
          jobs={draw.history}
          current={id}
          disabled={!!progress || draw.saving}
          open={(job) => draw.open(job)}
        />
      </section>
    </>
  );
}
