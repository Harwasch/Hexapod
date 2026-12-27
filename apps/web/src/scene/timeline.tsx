import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { Failed } from "./Status";
import { apiBase, isBrowserSession, read, SceneError } from "./api";
import { provenance, type Event, type Snapshot } from "./store";
import type { join } from "./room";
import { readActivity, type Activity } from "./progress";
import { duration, warp } from "./warp";

type Session = ReturnType<typeof join>;
const format = (ms: number) => new Date(ms).toLocaleTimeString("en-GB", { hour12: false });
const clock = (ms: number) =>
  new Date(ms).toLocaleTimeString("en-GB", { hour12: false, hour: "2-digit", minute: "2-digit" });
/** Slider steps across the whole track: positions, not times. */
const STEPS = 1_000_000;
/** A revision this recent counts as data arriving. */
const ARRIVING_MS = 15000;
/** Activity re-read while data arrives, and while it does not. */
const ACTIVITY_LIVE_MS = 5000;
const ACTIVITY_IDLE_MS = 15000;

/**
 * The place's busy spans (revision times), re-read on a timer. `null` while unknown, and for
 * good where the API has no activity route: the track is then linear, as before.
 */
function useActivity(place: string, start: number, live: boolean) {
  const [activity, setActivity] = useState<Activity | null>(null);
  useEffect(() => {
    const request = new AbortController();
    let timer: ReturnType<typeof setTimeout> | undefined;
    async function tick() {
      try {
        const next = await readActivity(place, start, Date.now(), request.signal);
        if (request.signal.aborted) return;
        setActivity(next);
      } catch (error) {
        if (request.signal.aborted) return;
        if (error instanceof SceneError && (error.status === 404 || error.status === 405)) return;
      }
      timer = setTimeout(() => void tick(), live ? ACTIVITY_LIVE_MS : ACTIVITY_IDLE_MS);
    }
    void tick();
    return () => {
      request.abort();
      clearTimeout(timer);
    };
  }, [place, start, live]);
  return activity;
}
function source(event: Event) {
  const key = event.payload.provenance;
  return typeof key === "string" && Object.hasOwn(provenance, key)
    ? (key as keyof typeof provenance)
    : "unknown";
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
              {!history && !isBrowserSession() && scan.stoppedAt && scan.sensorId && (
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
              {!history && !isBrowserSession() && scan.stoppedAt && (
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
          {error && <Failed>{error}</Failed>}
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
  live = false,
  onCursor,
}: {
  session: Session;
  place: string;
  /** A scan is recording and its phone is sending now. */
  live?: boolean;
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
  const activity = useActivity(place, start, live);
  const lastChange = activity?.lastChangeAt ? Date.parse(activity.lastChangeAt) : null;
  const arriving = live || (lastChange !== null && now - lastChange < ARRIVING_MS);
  const spans = useMemo(
    () =>
      activity?.spans.map((s) => ({ start: Date.parse(s.start), end: Date.parse(s.end) })) ?? null,
    [activity],
  );
  // Unknown activity: one busy span, a linear track. Data arriving: the last few seconds are
  // busy too, so Now never sits behind a collapsed gap while the phone sends.
  const axis = warp(
    start,
    end,
    spans === null
      ? [{ start, end }]
      : arriving
        ? [
            ...spans,
            { start: Math.min(Math.max(lastChange ?? 0, end - ARRIVING_MS), end - 1000), end },
          ]
        : spans,
  );
  const skip = useRef(axis.skip);
  useEffect(() => {
    skip.current = axis.skip;
  });
  const at = (t: number) => String(100 * axis.toX(t)) + "%";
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
          // Playback runs busy time and jumps each collapsed gap.
          const t = skip.current(cursor + Math.round(performance.now() - began));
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
                <button title={source(e)} key={e.id} onClick={() => jump(Date.parse(e.time))}>
                  <i style={{ background: provenance[source(e)] }} />
                  <span>
                    {typeof e.payload.label === "string" ? e.payload.label + " " : ""}
                    {e.kind === "object-pose" && typeof e.payload.state === "string"
                      ? `${e.elementRefs[0]?.slice("live-object:".length)} ${e.payload.state}`
                      : e.kind}
                  </span>
                  {e.revises && <RotateCcw aria-label="Revised" />}
                  <time>{format(Date.parse(e.time))}</time>
                </button>
              ))}
          </div>
        )}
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
        <div
          className="track"
          // The axis, for tests that seek to an instant: [t0, t1, x0, x1] per segment.
          data-axis={JSON.stringify(axis.segments.map((g) => [g.t0, g.t1, g.x0, g.x1]))}
        >
          <input
            aria-label="Time"
            type="range"
            min={0}
            max={STEPS}
            value={cursor === null ? STEPS : Math.round(axis.toX(cursor) * STEPS)}
            aria-valuetext={format(cursor ?? end)}
            onChange={(e) => {
              const x = +e.target.value;
              // Seeks send the real instant under the warped position.
              jump(x >= STEPS ? null : Math.round(axis.toT(x / STEPS)));
            }}
          />
          {axis.gaps.map((gap) => (
            <span
              key={gap.t0}
              className="gap"
              data-gap-ms={gap.t1 - gap.t0}
              title={format(gap.t0) + " – " + format(gap.t1)}
              style={{
                left: String(100 * gap.x0) + "%",
                width: String(100 * (gap.x1 - gap.x0)) + "%",
              }}
            >
              <b>{duration(gap.t1 - gap.t0)}</b>
            </span>
          ))}
          {scans.map((scan, i) => {
            const left = 100 * axis.toX(Date.parse(scan.startedAt));
            const right = scan.stoppedAt ? 100 * axis.toX(Date.parse(scan.stoppedAt)) : 100;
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
              title={source(e) + " · " + e.kind + " · " + format(Date.parse(e.time))}
              aria-label={"Jump to " + e.kind}
              onClick={() => jump(Date.parse(e.time))}
              style={{ left: at(Date.parse(e.time)), background: provenance[source(e)] }}
            />
          ))}
        </div>
        {cursor !== null && (
          <button className="belief" aria-pressed={then} onClick={() => setThen(!then)}>
            <History />
            {then ? "As believed" : "Latest"}
          </button>
        )}
        {!arriving && lastChange !== null && (
          <span className="quiet">No new data since {clock(lastChange)}</span>
        )}
        <button
          className="now"
          aria-pressed={cursor === null}
          data-arriving={arriving}
          onClick={() => jump(null)}
        >
          <i className={arriving ? "red pulse" : undefined} /> Now
        </button>
      </footer>
    </>
  );
}
