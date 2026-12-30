import { useEffect, useMemo, useRef, useState } from "react";
import { isVideoSource } from "../devices";
import type { Activity } from "../progress";
import type { Sensor } from "../room";
import { merge, PAUSE_MS, type Span } from "./axis";

const TICK_MS = 1000;
/** A camera quiet for longer than this was off in between. */
const OFF_MS = 10_000;

/** When each camera was on: what the server kept, and what this page sees itself. */
export function useSeen(sensors: Sensor[], activity: Activity | null) {
  const [here, setHere] = useState<ReadonlyMap<string, Span[]>>(new Map());
  const on = useRef<string[]>([]);
  useEffect(() => {
    on.current = sensors.filter((s) => s.fresh && isVideoSource(s.kind)).map((s) => s.id);
  });
  useEffect(() => {
    const timer = setInterval(() => {
      if (!on.current.length) return;
      const now = Date.now();
      setHere((current) => {
        const next = new Map(current);
        for (const id of on.current) {
          const spans = next.get(id) ?? [];
          const last = spans.at(-1);
          next.set(
            id,
            last && now - last.end < OFF_MS
              ? [...spans.slice(0, -1), { start: last.start, end: now }]
              : [...spans, { start: now, end: now }],
          );
        }
        return next;
      });
    }, TICK_MS);
    return () => clearInterval(timer);
  }, []);
  return useMemo(() => {
    const all = new Map(here);
    for (const { id, spans } of activity?.sensors ?? [])
      all.set(
        id,
        // The two overlap, or miss each other by the server's last note.
        merge(
          [
            ...spans.map((s) => ({ start: Date.parse(s.start), end: Date.parse(s.end) })),
            ...(all.get(id) ?? []),
          ],
          PAUSE_MS,
        ),
      );
    return all;
  }, [here, activity]);
}
