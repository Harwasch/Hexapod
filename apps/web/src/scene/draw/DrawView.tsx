import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { CameraOff, ThumbsDown, ThumbsUp } from "lucide-react";
import { Spinner } from "../Status";
import type { DrawPoll } from "./poll";
import { names } from "./api";
import type { DrawCamera } from "./camera";
import { History, Picture } from "./Picture";
import { IDLE_MS, left, useAuto } from "./useAuto";
import { useDraw, useSelectedDeletion } from "./useDraw";
import "./draw.css";

export function DrawView({
  place,
  view,
  active = true,
  resume,
  wake,
  presence,
  poll,
}: {
  active?: boolean;
  resume?: () => void;
  place: string;
  view: DrawCamera;
  wake?: () => void;
  presence?: (open: boolean) => void;
  poll?: DrawPoll;
}) {
  const draw = useDraw(place, wake, poll);
  usePresence(active && !!draw.status, presence);
  const auto = useAuto(place, view, draw, wake, poll);
  useSelectedDeletion(place, auto.session ? undefined : draw.cleanupId, draw.updateDeletion);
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
  const enabled = !!status && active && !auto.session;
  const { session, leave } = auto;
  useLayoutEffect(() => {
    if (session && !active) leave();
  }, [active, session, leave]);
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
  const remaining = left(status, model);
  const close = () => {
    if (auto.session) auto.leave("Auto off · Back");
    back();
    requestAnimationFrame(() => start.current?.focus());
  };
  return (
    <>
      {auto.urls.length > 0 && (
        <div className="draw-layer">
          <div className="draw-frame draw-auto">
            {auto.urls.map((url, i) => (
              <img key={url} src={url} alt={i === auto.urls.length - 1 ? names[model] : ""} />
            ))}
          </div>
        </div>
      )}
      {enabled && result && painted === id && (
        <Picture
          key={result.id + ":" + String(attempt)}
          job={result}
          retry={() => setAttempt((n) => n + 1)}
        />
      )}
      <section className="draw-bar" data-auto={auto.session} aria-label="Draw this view">
        {!auto.session &&
          !progress &&
          !result &&
          (!problem || problem === "Daily limit reached") && (
            <div className="segments" role="group" aria-label="Model">
              {status.models.map((key) => (
                <button key={key} aria-pressed={key === model} onClick={() => draw.choose(key)}>
                  {names[key]}
                </button>
              ))}
            </div>
          )}
        {!!draw.unconfirmed && (
          <span role="alert">
            {draw.unconfirmed} {draw.unconfirmed === 1 ? "deletion" : "deletions"} unconfirmed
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
            <button className="primary" onClick={close}>
              Back to 3D
            </button>
          </>
        ) : auto.session ? (
          <button className="primary" onClick={close}>
            Back to 3D
          </button>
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
              onClick={() => {
                auto.leave();
                draw.start(view.capture());
              }}
            >
              Draw this view
            </button>
          </>
        )}
        {!draw.sensor && !progress && (auto.session || (!result && (!problem || draw.limited))) && (
          <div className="draw-toggle">
            <button
              aria-pressed={auto.on}
              disabled={!auto.on && (!!draw.limited || draw.saving)}
              onClick={() => (auto.on ? auto.leave() : auto.start())}
            >
              Auto
            </button>
            {remaining !== undefined && <span>{remaining} left</span>}
            {auto.busy && (
              <span role="status" aria-label="Drawing">
                <Spinner />
              </span>
            )}
          </div>
        )}
        {auto.reason && !problem && <span role="status">{auto.reason}</span>}
        <History
          jobs={draw.history}
          current={id}
          disabled={!!progress || draw.saving}
          open={(job) => {
            auto.leave();
            draw.open(job);
          }}
        />
      </section>
    </>
  );
}

const RENEW_MS = 20_000;

function usePresence(enabled: boolean, send?: (open: boolean) => void) {
  const lastTouch = useRef<number | undefined>(undefined);
  useEffect(() => {
    if (!enabled) return;
    lastTouch.current ??= Date.now();
    let timer: ReturnType<typeof setTimeout>;
    let open = false;

    function close() {
      clearTimeout(timer);
      if (open) send?.(false);
      open = false;
    }
    function renew() {
      clearTimeout(timer);
      const left = IDLE_MS - (Date.now() - (lastTouch.current ?? 0));
      if (!send || document.hidden || left <= 0) return close();
      send(true);
      open = true;
      timer = setTimeout(renew, Math.min(left, RENEW_MS));
    }
    function touch() {
      lastTouch.current = Date.now();
      if (!open) renew();
    }
    const inputs = ["pointerdown", "keydown", "wheel", "click"];
    for (const name of inputs) window.addEventListener(name, touch, true);
    document.addEventListener("visibilitychange", renew);
    renew();
    return () => {
      close();
      document.removeEventListener("visibilitychange", renew);
      for (const name of inputs) window.removeEventListener(name, touch, true);
    };
  }, [enabled, send]);
}
