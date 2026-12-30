import type { Span } from "./axis";
import type { Mark } from "./marks";
import { MarkIcon } from "./icons";
import type { Row } from "./rows";
import { clamp, histogram, project, ticks } from "./scale";

function Activity({
  events,
  view,
  width,
  height,
}: {
  events: Mark[];
  view: Span;
  width: number;
  height: number;
}) {
  const bins = histogram(events, view, width);
  const peak = Math.max(1, ...bins);
  const bars = bins
    .map((count, i) =>
      count
        ? "M" +
          String(Math.round((i * width) / bins.length) + 1) +
          " " +
          String(height - 2) +
          "v-" +
          String((count * (height - 4)) / peak)
        : "",
    )
    .join("");
  return (
    <path
      className="activity"
      d={bars}
      stroke="currentColor"
      strokeWidth={2}
      data-peak={peak}
      data-count={bins.reduce((a, b) => a + b, 0)}
    />
  );
}

/** Independent layers: a detection appears in its own row and counts only once in Activity. */
export function Trace({
  row,
  width,
  height,
  view,
  selected,
}: {
  row: Row;
  width: number;
  height: number;
  view: Span;
  selected?: string;
}) {
  const at = (t: number) => Math.round(project(view, t) * width);
  const events = row.events.filter((m) => m.t >= view.start && m.t <= view.end);
  return (
    <svg
      className="trace"
      data-row={row.id}
      aria-hidden="true"
      width={width}
      height={height}
      style={{ color: row.tint ? "var(" + row.tint + ")" : undefined }}
    >
      {row.id === "activity" ? (
        <Activity events={events} view={view} width={width} height={height} />
      ) : (
        <>
          {row.spans.map(({ start, end }, i) => {
            if (start > view.end || end < view.start) return null;
            const scan = row.id === "scans";
            const size = scan ? Math.min(10, height / 2) : 2;
            const left = clamp(at(start), 0, width - 2),
              right = clamp(at(end), left + 2, width);
            return (
              <rect
                key={i}
                x={left}
                width={right - left}
                height={size}
                y={Math.round((height - size) / 2)}
                fill="currentColor"
              />
            );
          })}
          {events.map((m, i) => {
            const x = clamp(at(m.t), 1, width - 1);
            const before = events[i - 1],
              after = events[i + 1];
            const space =
              view.end - view.start < 86400000 &&
              (!before || x - at(before.t) > 16) &&
              (!after || at(after.t) - x > 16);
            return (
              <g
                key={m.id}
                aria-label={m.text}
                transform={"translate(" + String(x) + "," + String(height / 2) + ")"}
                style={{ color: m.id === selected ? "var(--ink)" : undefined }}
              >
                {space && x > 6 && x < width - 6 ? (
                  <g transform="translate(-6,-6)">
                    <MarkIcon icon={m.icon} size={12} />
                  </g>
                ) : (
                  <rect x="-1" y="-5" width="2" height="10" fill="currentColor" />
                )}
              </g>
            );
          })}
        </>
      )}
    </svg>
  );
}

export function Ruler({ view, width, readout }: { view: Span; width: number; readout?: number }) {
  return (
    <svg className="ruler" aria-hidden="true" width={width} height={29}>
      {ticks(view, width).map(({ t, next, label }) => {
        const x = Math.round(project(view, t) * width);
        const interval = (project(view, next) - project(view, t)) * width;
        const steps = Math.max(1, Math.floor(interval / 10));
        const left = clamp(x - label.length * 3.4, 0, width - label.length * 7);
        const clear =
          readout === undefined || left + label.length * 7 < readout - 6 || left > readout + 148;
        return (
          <g key={t} transform={"translate(" + String(x) + ",0)"}>
            {x >= 0 && x <= width && (
              <text className={clear ? "" : "under-clock"} y="14" x={left - x}>
                {label}
              </text>
            )}
            <path
              stroke="currentColor"
              d={Array.from(
                { length: steps },
                (_, i) =>
                  "M" +
                  String(Math.round((i * interval) / steps) + 0.5) +
                  " 29v-" +
                  (i ? "3" : "7"),
              ).join("")}
            />
          </g>
        );
      })}
    </svg>
  );
}
