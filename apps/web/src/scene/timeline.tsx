import { useEffect, useState } from "react";
import { useStore } from "zustand";
import { ChevronDown, History, ListFilter, Pause, Play, RotateCcw } from "lucide-react";
import { provenance, type Event } from "./store";
import type { join } from "./room";

type Session = ReturnType<typeof join>;
const format = (ms: number) => new Date(ms).toLocaleTimeString("en-GB", { hour12: false });
function color(event: Event) {
  const key = event.payload.provenance;
  return typeof key === "string" && Object.hasOwn(provenance, key)
    ? provenance[key as keyof typeof provenance]
    : provenance.unknown;
}

export function Timeline({
  session,
  onCursor,
}: {
  session: Session;
  onCursor: (t: number | null) => void;
}) {
  const store = session.state.store;
  const start = useStore(store, (s) => s.start);
  const events = useStore(store, (s) => s.events);
  const review = useStore(store, (s) => s.review);
  const [then, setThen] = useState(false);
  const [cursor, setCursor] = useState<number | null>(null);
  const [now, setNow] = useState(Date.now);
  const [until, setUntil] = useState<number | null>(null);
  const play = until !== null;
  const [open, setOpen] = useState(true);
  const end = Math.max(now, start + 1, cursor ?? 0);
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, []);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const began = performance.now();
    // One history read in flight. Preserve playback speed under a slow API
    // without continually aborting a request before it can display a frame.
    void session.seek(cursor, then).then(() => {
      if (stopped) return;
      onCursor(cursor);
      if (cursor === null || until === null) return;
      timer = setTimeout(
        () => {
          const t = cursor + Math.round(performance.now() - began);
          if (t >= until) {
            setUntil(null);
            setCursor(null);
            setThen(false);
          } else setCursor(t);
        },
        Math.max(0, 150 - (performance.now() - began)),
      );
    });
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [session, cursor, then, onCursor, until]);
  function jump(t: number | null) {
    setUntil(null);
    if (t === null) setThen(false);
    setCursor(t);
  }
  const rows = review?.events ?? events;
  return (
    <>
      <section className="events" aria-label="Event log">
        <button className="log" aria-expanded={open} onClick={() => setOpen(!open)}>
          <ListFilter /> Events <b>{rows.length}</b>
          <ChevronDown />
        </button>
        {open && rows.length > 0 && (
          <div>
            {rows
              .slice()
              .reverse()
              .map((e) => (
                <button key={e.id} onClick={() => jump(Date.parse(e.time))}>
                  <i style={{ background: color(e) }} />
                  <span>
                    {typeof e.payload.label === "string" ? e.payload.label + " " : ""}
                    {e.kind}
                  </span>
                  {e.revises && <RotateCcw aria-label="Revised" />}
                  <time>{format(Date.parse(e.time))}</time>
                </button>
              ))}
          </div>
        )}
      </section>
      <section className="legend" aria-label="Provenance">
        {Object.entries(provenance).map(([label, value]) => (
          <span key={label}>
            <i style={{ background: value }} />
            {label}
          </span>
        ))}
      </section>
      <footer>
        <button
          className="play"
          aria-label={play ? "Pause" : "Play"}
          onClick={() => {
            if (cursor === null) setCursor(start);
            setUntil(play ? null : Date.now());
          }}
        >
          {play ? <Pause /> : <Play />}
        </button>
        <time>{format(cursor ?? end)}</time>
        <div className="track">
          <input
            aria-label="Time"
            type="range"
            min={start}
            max={end}
            value={cursor ?? end}
            aria-valuetext={format(cursor ?? end)}
            onChange={(e) => jump(+e.target.value === end ? null : +e.target.value)}
          />
          {events.map((e) => (
            <button
              key={e.id}
              title={e.kind + " · " + format(Date.parse(e.time))}
              aria-label={"Jump to " + e.kind}
              onClick={() => jump(Date.parse(e.time))}
              style={{
                left:
                  String(
                    Math.min(
                      100,
                      Math.max(0, (100 * (Date.parse(e.time) - start)) / (end - start)),
                    ),
                  ) + "%",
                background: color(e),
              }}
            />
          ))}
        </div>
        {cursor !== null && (
          <button className="belief" aria-pressed={then} onClick={() => setThen(!then)}>
            <History />
            {then ? "As believed" : "Latest"}
          </button>
        )}
        <button aria-pressed={cursor === null} onClick={() => jump(null)}>
          <i className="red" /> Now
        </button>
      </footer>
    </>
  );
}
