import type { Span } from "./axis";
import type { Mark } from "./marks";
import type { Recording } from "./recordings";
import { project } from "./scale";

export interface Row {
  id: string;
  name: string;
  events: Mark[];
  spans: Span[];
  tint?: string;
}

export function rowsOf(sources: Recording[], events: Mark[], alerts: boolean): Row[] {
  const cameras = sources.filter((s) => !s.phone);
  const scans: Row = {
    id: "scans",
    name: "Scans",
    events: [],
    spans: sources.filter((s) => s.phone).flatMap((s) => s.spans),
  };
  if (!cameras.length && !events.length && !alerts) return [scans];
  return [
    { id: "activity", name: "Activity", events, spans: [] },
    scans,
    ...cameras.map((c) => ({ ...c, events: [] })),
    { id: "people", name: "People", events: events.filter((m) => m.row === "people"), spans: [] },
    {
      id: "changes",
      name: "Changes",
      events: events.filter((m) => m.row === "changes"),
      spans: [],
    },
    { id: "alerts", name: "Alerts", events: events.filter((m) => m.alert), spans: [] },
  ];
}

/** Tiny scans snap to the final frame. For longer scans only snap near a boundary. */
export function snapScan(scans: Span[], view: Span, width: number, x: number) {
  let best: number | undefined;
  let distance = 6;
  for (const { start, end } of scans) {
    const a = project(view, start) * width,
      b = project(view, end) * width;
    if (a > width || b < 0) continue;
    const short = b - a < 7;
    const d = short ? Math.abs((a + b) / 2 - x) : Math.min(Math.abs(a - x), Math.abs(b - x));
    if (d < distance) {
      distance = d;
      best = short || Math.abs(b - x) < Math.abs(a - x) ? end : start;
    }
  }
  return best;
}
