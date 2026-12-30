import { useEffect, useState, type ReactNode } from "react";
import { createPortal } from "react-dom";
import type { join } from "../room";
import { date, stamp } from "../timeline/times";
import { Percent } from "./View";
import { Switch } from "./Expert";

type Session = ReturnType<typeof join>;
type Pair = ReturnType<Session["view"]["compare"]>;
export type Pins = (dates: number[]) => void;
function PairView({
  session,
  dates,
  pins,
  start,
  end,
}: {
  start: number;
  end: number;
  pins: Pins;
  session: Session;
  dates: number[];
}) {
  const [left, setLeft] = useState(start);
  const [right, setRight] = useState(end);
  const [split, divide] = useState(50);
  const [pair, show] = useState<Pair>();
  const [failure, failed] = useState(false);
  const [attempt, retry] = useState(0);
  const { view } = session;
  useEffect(() => {
    pins([left, right]);
    return () => pins([]);
  }, [pins, left, right]);
  useEffect(() => {
    const request = new AbortController();
    let active: Pair | undefined;

    void Promise.all([
      session.instant(left, request.signal),
      session.instant(right, request.signal),
    ])
      .then(([a, b]) => {
        if (request.signal.aborted) return;
        active = view.compare(a, b);
        show(active);
      })
      .catch(() => {
        if (!request.signal.aborted) failed(true);
      });
    return () => {
      request.abort();
      active?.remove();
      failed(false);
      show(undefined);
    };
  }, [session, view, left, right, attempt]);
  useEffect(() => pair?.split(split), [pair, split]);
  function picker(label: string, value: number, choose: (v: number) => void) {
    return (
      <label className="tool-read">
        {label}
        <select
          aria-label={label + " date"}
          value={value}
          onChange={(e) => choose(Number(e.target.value))}
        >
          {dates.map((t) => (
            <option key={t} value={t}>
              {stamp(t)}
            </option>
          ))}
        </select>
      </label>
    );
  }
  function change(n: number) {
    divide(Math.max(0, Math.min(100, n || 0)));
  }

  return (
    <>
      {picker("Left", left, setLeft)}
      {picker("Right", right, setRight)}
      <div className="tool-read">
        Split
        <div className="date-pins" aria-hidden="true">
          {dates.map((t) => (
            <i
              key={t}
              data-selected={t === left || t === right}
              style={{ left: String(((t - start) / (end - start)) * 100) + "%" }}
            />
          ))}
        </div>
        <Percent name="Split" value={split} change={change} initial={50} />
      </div>
      {failure ? (
        <button onClick={() => retry(attempt + 1)}>Retry</button>
      ) : !pair ? (
        <div role="status">Loading…</div>
      ) : (
        createPortal(
          <div className="comparison">
            <div className="divider" style={{ left: String(split) + "%" }} />
            <div
              className="date-labels"
              style={{ left: "clamp(118px, " + String(split) + "%, 100% - 118px)" }}
            >
              <span className="surface-label">{date(left)}</span>
              <span className="surface-label">{date(right)}</span>
            </div>
            <input
              type="range"
              aria-label="Compare dates"
              value={split}
              onChange={(e) => change(e.target.valueAsNumber)}
            />
            <button className="compare-retry" onClick={() => retry(attempt + 1)}>
              Retry
            </button>
          </div>,
          view.host,
        )
      )}
    </>
  );
}

export function Compare({
  pins,
  session,
  dates,
  children,
}: {
  pins: Pins;
  session: Session;
  dates: number[];
  children: ReactNode;
}) {
  const [on, toggle] = useState(false);
  const start = dates[0],
    end = dates.at(-1);
  if (start === undefined || end === undefined || start === end) return <>{children}</>;
  return (
    <>
      <Switch name="Compare" on={on} change={() => toggle(!on)} />
      {on ? (
        <PairView
          start={start}
          end={end}
          pins={pins}
          key={dates.join()}
          dates={dates}
          session={session}
        />
      ) : (
        children
      )}
    </>
  );
}
