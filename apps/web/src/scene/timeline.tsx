import { useCallback, useEffect, useState } from "react";
import { useStore } from "zustand";
import {
  ScanLine,
  ArrowRightLeft,
  ChevronDown,
  History,
  ListFilter,
  Pause,
  Play,
  RotateCcw,
  Trash2,
} from "lucide-react";
import { Confirm, Undo } from "./Confirm";
import { apiBase, read } from "./api";
import { provenance, type Event, type Snapshot } from "./store";
import type { join } from "./room";

type Session = ReturnType<typeof join>;
const format = (ms: number) => new Date(ms).toLocaleTimeString("en-GB", { hour12: false });
function color(event: Event) {
  const key = event.payload.provenance;
  return typeof key === "string" && Object.hasOwn(provenance, key)
    ? provenance[key as keyof typeof provenance]
    : provenance.unknown;
}

type Scan = NonNullable<Snapshot["scans"]>[number];
const shortDate = new Intl.DateTimeFormat(undefined, { month: "short", day: "numeric" });

function Scans({
  session,
  scans,
  place,
  jump,
  history,
}: {
  session: Session;
  history: boolean;
  scans: Scan[];
  place: string;
  jump: (ms: number) => void;
}) {
  const [open, setOpen] = useState(false);
  const [selected, select] = useState<string>();
  const [choices, setChoices] = useState<Snapshot["scene"][]>([]);
  const [busy, setBusy] = useState(false);
  const [error, fail] = useState("");
  const [deleting, setDeleting] = useState<{ id: string; index: number }>();
  const [undo, setUndo] = useState<string>();
  const clearUndo = useCallback(() => setUndo(undefined), []);
  useEffect(() => {
    if (!selected) return;
    const request = new AbortController();
    void read<Snapshot["scene"][]>(apiBase + "/scenes", request.signal)
      .then((rows) => {
        if (!request.signal.aborted) setChoices(rows.filter((row) => row.id !== place));
      })
      .catch(() => {
        if (!request.signal.aborted) fail("Offline");
      });
    return () => request.abort();
  }, [selected, place]);
  async function move(scan: string, destination: string) {
    setBusy(true);
    fail("");
    try {
      await session.move(scan, destination);
      select(undefined);
      setOpen(false);
    } catch {
      fail("Move failed");
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="scan-list">
      <button
        aria-expanded={open}
        aria-label="Scans"
        onClick={() => {
          setOpen(!open);
          select(undefined);
          fail("");
        }}
      >
        <ScanLine />
        {scans.length}
        <ChevronDown />
      </button>
      {open && (
        <section aria-label="Scans">
          <h2>Scans</h2>
          {scans.map((scan, index) => (
            <div key={scan.id} className="scan-row">
              <button
                aria-label={"Jump to scan " + String(index + 1)}
                onClick={() => jump(Date.parse(scan.stoppedAt ?? scan.startedAt))}
              >
                <b>{String(index + 1).padStart(2, "0")}</b>
                <span>{shortDate.format(Date.parse(scan.startedAt))}</span>
                <time>
                  {format(Date.parse(scan.startedAt))} –{" "}
                  {scan.stoppedAt ? format(Date.parse(scan.stoppedAt)) : "Now"}
                </time>
              </button>
              {!history && scan.stoppedAt && scan.sensorId && (
                <button
                  disabled={busy}
                  aria-label={"Move scan " + String(index + 1)}
                  title="Move scan"
                  onClick={() => {
                    fail("");
                    setChoices([]);
                    select(selected === scan.id ? undefined : scan.id);
                  }}
                >
                  <ArrowRightLeft />
                </button>
              )}
              {!history && scan.stoppedAt && (
                <button
                  aria-label={"Delete scan " + String(index + 1)}
                  title="Delete scan"
                  onClick={() => setDeleting({ id: scan.id, index })}
                >
                  <Trash2 />
                </button>
              )}
              {!history && selected === scan.id && (
                <form
                  onSubmit={(event) => {
                    event.preventDefault();
                    const destination = new FormData(event.currentTarget).get("destination");
                    if (typeof destination === "string" && destination)
                      void move(scan.id, destination);
                  }}
                >
                  <select aria-label="Destination" name="destination" required defaultValue="">
                    <option value="" disabled>
                      Place
                    </option>
                    {choices.map((row) => (
                      <option value={row.id} key={row.id}>
                        {row.name} · {shortDate.format(Date.parse(row.createdAt))} ·{" "}
                        {row.id.slice(0, 4)}
                      </option>
                    ))}
                  </select>
                  <button disabled={busy}>{busy ? "Moving…" : "Move"}</button>
                </form>
              )}
            </div>
          ))}
          {error && <div role="alert">{error}</div>}
        </section>
      )}
      {deleting && (
        <Confirm
          title={"Delete scan " + String(deleting.index + 1) + "?"}
          onClose={() => setDeleting(undefined)}
          onConfirm={async () => {
            await session.deleteScan(deleting.id);
            setUndo(deleting.id);
          }}
        />
      )}
      {undo && <Undo onDone={clearUndo} onUndo={() => session.restoreScan(undo)} />}
    </div>
  );
}

export function Timeline({
  session,
  place,
  onCursor,
}: {
  session: Session;
  place: string;
  onCursor: (t: number | null) => void;
}) {
  const store = session.state.store;
  const currentScans = useStore(store, (s) => s.scans);
  const start = useStore(store, (s) => s.start);
  const events = useStore(store, (s) => s.events);
  const review = useStore(store, (s) => s.review);
  const [then, setThen] = useState(false);
  const scans = then ? (review?.scans ?? currentScans) : currentScans;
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
        {scans.length > 0 && (
          <Scans
            session={session}
            history={cursor !== null}
            place={place}
            scans={scans}
            jump={jump}
          />
        )}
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
          {scans.map((scan, i) => {
            const left = (100 * (Date.parse(scan.startedAt) - start)) / (end - start);
            const right = scan.stoppedAt
              ? (100 * (Date.parse(scan.stoppedAt) - start)) / (end - start)
              : 100;
            return (
              <button
                key={scan.id}
                className="scan-interval"
                title={"Scan " + String(i + 1) + " · " + format(Date.parse(scan.startedAt))}
                aria-label={"Scan " + String(i + 1) + " start"}
                onClick={() => jump(Date.parse(scan.startedAt))}
                style={{ left: String(left) + "%", width: String(Math.max(0, right - left)) + "%" }}
              />
            );
          })}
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
