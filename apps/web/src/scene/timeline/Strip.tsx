import { useLayoutEffect, useRef, useState, type ReactNode } from "react";
import type { Axis, Span } from "./axis";
import type { Mark } from "./marks";
import { Above } from "./Above";
import { day } from "./times";
import type { Row } from "./rows";
import { Trace, Ruler } from "./Trace";
import { clamp, duration, exact, instant, project, windowAt } from "./scale";
import { useRuler, type Point } from "./useRuler";

function Overview({
  full,
  view,
  change,
  events,
  width,
}: {
  full: Span;
  view: Span;
  change: (s: Span) => void;
  events: Mark[];
  width: number;
}) {
  const offset = useRef(0);
  const size = duration(view);
  const move = (start: number) => change(windowAt(full, start, size));
  return (
    <div
      className="overview"
      role="slider"
      aria-label="Visible range"
      tabIndex={0}
      aria-valuemin={full.start}
      aria-valuemax={full.end - size}
      aria-valuenow={view.start}
      aria-valuetext={exact(view.start) + " – " + exact(view.end)}
      onKeyDown={(e) => {
        const shifts: Record<string, number> = {
          Home: full.start,
          End: full.end - size,
          ArrowRight: view.start + size / 4,
          ArrowLeft: view.start - size / 4,
        };
        const t = shifts[e.key];
        if (t === undefined) return;
        e.preventDefault();
        move(t);
      }}
      onPointerDown={(e) => {
        e.currentTarget.setPointerCapture(e.pointerId);
        const t = instant(full, (e.clientX - e.currentTarget.getBoundingClientRect().left) / width);
        offset.current = t >= view.start && t <= view.end ? t - view.start : size / 2;
        move(t - offset.current);
      }}
      onPointerMove={(e) => {
        if (e.currentTarget.hasPointerCapture(e.pointerId))
          move(
            instant(full, (e.clientX - e.currentTarget.getBoundingClientRect().left) / width) -
              offset.current,
          );
      }}
    >
      <svg width={width} height="4" aria-hidden="true">
        <rect width="100%" height="4" fill="var(--line)" />
        <path
          stroke="var(--mute)"
          d={events
            .map((m) => "M" + String(Math.round(project(full, m.t) * width)) + " 0v4")
            .join("")}
        />
        <rect
          x={Math.min(width - 2, project(full, view.start) * width)}
          width={Math.max(2, (size / duration(full)) * width)}
          height="4"
          fill="var(--ink)"
        />
      </svg>
    </div>
  );
}

export function Strip({
  axis,
  view,
  change,
  open,
  rows,
  events,
  dates,
  cursor,
  play,
  live,
  selected,
  onToggle,
  onSeek,
  onOpen,
  onGroup,
  onNear,
  card,
  options,
  devices,
  spans,
}: {
  axis: Axis;
  view: Span;
  change: (s: Span) => void;
  open: boolean;
  rows: Row[];
  events: Mark[];
  dates?: number[];
  cursor: number | null;
  play: boolean;
  live: boolean;
  selected: Mark | null;
  onToggle: () => void;
  onSeek: (t: number | null, m?: Mark) => void;
  onOpen: (open: boolean) => void;
  onGroup: (group: Mark[]) => void;
  onNear: () => void;
  card: (point: Point) => ReactNode;
  options: ReactNode;
  devices: number;
  spans: number;
}) {
  const [size, setSize] = useState({ width: 1, height: 24 });
  const { width, height } = size;
  const at = cursor ?? axis.end;
  const { line, handlers, point, selection, keys } = useRuler({
    full: axis,
    view,
    change,
    events,
    rows,
    at,
    width,
    open,
    play,
    onOpen,
    onSeek,
    onToggle,
    onGroup,
  });
  useLayoutEffect(() => {
    const el = line.current;
    if (!el) return;
    const measure = () =>
      setSize({
        width: Math.max(1, el.clientWidth),
        height: parseInt(getComputedStyle(el).getPropertyValue("--row")) || 24,
      });
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(el);
    window.addEventListener("resize", measure);
    return () => {
      observer.disconnect();
      window.removeEventListener("resize", measure);
    };
  }, [line]);
  const x = project(view, at) * width;
  const off = x < 0 || x > width;
  const left = clamp(x + 156 < width ? x + 6 : x - 150, 0, Math.max(0, width - 150));
  const label = exact(at);
  const first = day(view.start),
    last = day(view.end);
  const scans = rows.find((r) => r.id === "scans");
  const activity = rows.find((r) => r.id === "activity");
  const readout = (
    <span className="line-when">
      {off ? (
        <button
          onClick={() => change(windowAt(axis, at - duration(view) / 2, duration(view)))}
          aria-label={"Return to " + label}
        >
          {x < 0 ? "← " : ""}
          {label}
          {x > width ? " →" : ""}
        </button>
      ) : (
        <time>{label}</time>
      )}
      {selected && <strong title={selected.text}>{selected.text}</strong>}
      {options}
    </span>
  );
  return (
    <div className="history">
      {open && (
        <div className="row-labels">
          {rows.map((r) => (
            <span className="line-name" key={r.id} title={r.name}>
              {r.name}
            </span>
          ))}
        </div>
      )}
      <div className="rail">
        <div
          ref={line}
          className="track"
          data-lanes={devices}
          data-spans={spans}
          data-axis={JSON.stringify(axis.stretches.map((s) => [s.t0, s.t1, s.x0, s.x1]))}
          data-start={view.start}
          data-end={view.end}
          onPointerEnter={onNear}
          {...handlers}
        >
          <input
            aria-label="Time"
            type="range"
            min={axis.start}
            max={axis.end}
            step={1}
            value={at}
            aria-valuetext={label}
            onKeyDown={keys}
            onChange={(e) => onSeek(+e.target.value >= axis.end ? null : +e.target.value)}
          />
          <Ruler view={view} width={width} readout={left} />
          {!open && (
            <div className="limits">
              <span>{first}</span>
              {last !== first && <span>{last}</span>}
            </div>
          )}
          {open ? (
            rows.map((row) => (
              <Trace
                key={row.id}
                row={row}
                view={view}
                width={width}
                height={height}
                selected={selected?.id}
              />
            ))
          ) : (
            <>
              {activity && <Trace row={activity} view={view} width={width} height={26} />}
              {scans && <Trace row={scans} view={view} width={width} height={14} />}
            </>
          )}
          {selection && (
            <span
              className="selection"
              style={{ left: selection.start, width: duration(selection) }}
            />
          )}
          {dates?.length
            ? dates.map((t, i) => (
                <span
                  className="compare-pin"
                  key={i}
                  style={{ left: clamp(project(view, t) * width, 0, width - 1) }}
                />
              ))
            : !off && (
                <button
                  className={"knob" + (live && cursor === null ? " live" : "")}
                  data-arriving={live}
                  aria-label="Time handle"
                  onMouseDown={(e) => e.preventDefault()}
                  style={{ left: clamp(x, 0, width - 1) }}
                  onClick={(e) => {
                    if (!e.detail) onOpen(true);
                  }}
                />
              )}
          {point && !play && (
            <Above className="line-card" x={point.x}>
              {card(point)}
            </Above>
          )}
        </div>
        <div className="readout" style={{ left }}>
          {readout}
        </div>
        {open && duration(view) < duration(axis) && (
          <Overview full={axis} view={view} change={change} events={events} width={width} />
        )}
      </div>
    </div>
  );
}
