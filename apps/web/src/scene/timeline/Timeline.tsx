import { useEffect, useMemo, useRef, useState } from "react";
import { useStore } from "zustand";
import "./timeline.css";
import { Confirm } from "../Confirm";
import { isBrowserSession } from "../api";
import { devices, isCamera } from "../devices";
import type { join, Sensor } from "../room";
import { useAlerts, useNews } from "./alerts";
import { axis as build } from "./axis";
import { Card } from "./Card";
import { geometry } from "./geometry";
import { lanes as laneRows } from "./lanes";
import { useHidden } from "./look";
import { mark as markOf, rowsOf, type Mark } from "./marks";
import { News } from "./News";
import { ScanOptions } from "./ScanOptions";
import { Show } from "./Show";
import { Strip } from "./Strip";
import { stamp } from "./times";
import { useActivity } from "./useActivity";
import { useGrow } from "./useGrow";
import { useSeen } from "./useSeen";

type Session = ReturnType<typeof join>;
/** Playback moves time this often. */
const STEP_MS = 100;
/** Playback stops this long at each mark. */
const HOLD_MS = 900;
/** An event with no recording around it still gets a place on the line. */
const EVENT_MS = 30_000;
/** Room the date over the handle needs above the line. */
const BUBBLE = 46;

export function Timeline({
  session,
  place,
  sensors,
  live = false,
  onCursor,
  onDeleted,
}: {
  session: Session;
  place: string;
  sensors: Sensor[];
  /** A scan is recording and its phone is sending now. */
  live?: boolean;
  onCursor: (t: number | null) => void;
  /** A scan was deleted, so its Undo can be offered. */
  onDeleted: (scan: string) => void;
}) {
  const store = session.state.store;
  const scans = useStore(store, (s) => s.scans);
  const start = useStore(store, (s) => s.start);
  const events = useStore(store, (s) => s.events);
  const [cursor, setCursor] = useState<number | null>(null);
  const [play, setPlay] = useState(false);
  const [selected, select] = useState<Mark | null>(null);
  const [open, setOpen] = useState(false);
  const [now, setNow] = useState(Date.now);
  const [deleting, setDeleting] = useState<string>();
  const [hidden, show] = useHidden();
  const alerts = useAlerts(place);
  const e = useGrow(open);
  const arriving = live || sensors.some((s) => s.fresh && isCamera(s.kind));

  useEffect(() => {
    if (!arriving) return;
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, [arriving]);
  const activity = useActivity(place, start, live);
  const seen = useSeen(sensors, activity);
  const all = laneRows(devices(sensors), scans, seen, now);
  const marks = useMemo(
    () =>
      events
        .map(markOf)
        // Marks of an alert that was removed go with it.
        .filter((m) => m !== null)
        .filter((m) => !m.alert || alerts.list.some((a) => a.id === m.alert))
        .sort((a, b) => a.t - b.t),
    [events, alerts.list],
  );
  const [news, dismiss] = useNews(marks, alerts.list);
  const spans = [
    ...all.flatMap((l) => l.spans),
    ...marks.map((m) => ({ start: m.t - EVENT_MS, end: Math.min(m.t + EVENT_MS, now) })),
  ];
  const axis = build(
    // No device to show a line for: any time the place changed.
    all.length
      ? spans
      : [
          ...spans,
          ...(activity?.spans ?? []).map((s) => ({
            start: Date.parse(s.start),
            end: Date.parse(s.end),
          })),
        ],
    { start, end: Math.max(now, start + 1) },
  );
  const lanes = all.filter((l) => !hidden.has(l.id));
  const shown = marks.filter((m) => !hidden.has(m.row));
  const shownRows = rowsOf(shown, alerts.list);

  const latest = useRef({ axis, shown });
  useEffect(() => {
    latest.current = { axis, shown };
  });
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const began = performance.now();
    // One history read in flight. Preserve playback speed under a slow API
    // without continually aborting a request before it can display a frame.
    void session.seek(cursor).then(() => {
      if (stopped) return;
      onCursor(cursor);
      if (cursor === null || !play) return;
      const holding = latest.current.shown.some((m) => m.t === cursor);
      timer = setTimeout(
        () => {
          const { axis, shown } = latest.current;
          const seconds = (holding ? STEP_MS : performance.now() - began) / 1000;
          const x = axis.toX(cursor) + seconds / axis.playSeconds;
          if (x >= 1) {
            setPlay(false);
            setCursor(null);
            select(null);
            return;
          }
          let t = axis.toT(x);
          // At a stretch's end: on to the next one.
          if (t <= cursor) t = axis.stretches.find((s) => s.t0 > cursor)?.t0 ?? cursor + 1;
          const next = shown.find((m) => m.t > cursor && m.t <= t);
          setCursor(next?.t ?? t);
          select(next ?? null);
        },
        holding ? HOLD_MS : Math.max(0, STEP_MS - (performance.now() - began)),
      );
    });
    return () => {
      stopped = true;
      clearTimeout(timer);
    };
  }, [session, cursor, onCursor, play]);

  function seek(t: number | null, mark?: Mark) {
    setPlay(false);
    setCursor(t);
    select(mark ?? null);
  }
  function toggle() {
    if (!play && cursor === null) setCursor(axis.start);
    if (!play) select(null);
    setPlay(!play);
  }

  // Touching the model, or Escape, makes the line small again.
  useEffect(() => {
    if (!open) return;
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Element && event.target.closest("main")) setOpen(false);
    };
    const escape = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  const g = geometry(shownRows.length, lanes.length, e);
  const past = cursor !== null;
  // The model's own buttons move up out of the way of the opened line and the date.
  const footer = useRef<HTMLElement>(null);
  const lift = Math.round(g.height - g.closed + (past ? BUBBLE : 0));
  useEffect(() => {
    const page = footer.current?.parentElement;
    page?.style.setProperty("--lift", String(lift) + "px");
    return () => void page?.style.removeProperty("--lift");
  }, [lift]);

  const at = cursor ?? axis.end;
  const text = past ? stamp(at, axis.at(at)) : arriving ? "Live" : "Now";
  const scan = past
    ? scans.findLast(
        (s) => s.stoppedAt && Date.parse(s.startedAt) <= at && at <= Date.parse(s.stoppedAt),
      )
    : undefined;
  return (
    <footer className="line" ref={footer} style={{ height: g.closed }}>
      <div className="line-dock" data-open={open} style={{ height: g.height }}>
        <button
          className="line-grip"
          aria-label={open ? "Shrink timeline" : "Expand timeline"}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        />
        <Strip
          axis={axis}
          geometry={g}
          e={e}
          lanes={lanes}
          rows={shownRows}
          marks={shown}
          cursor={cursor}
          play={play}
          live={arriving}
          arriving={arriving}
          selected={selected}
          text={text}
          onToggle={toggle}
          onSeek={seek}
          onPick={(m) => seek(m.t, m)}
          onOpen={() => setOpen(true)}
          onNear={() => session.prepare(at)}
          card={(point) => (
            <Card session={session} axis={axis} lanes={lanes} sensors={sensors} point={point} />
          )}
          bubble={
            past && (
              <>
                {selected && <strong>{selected.text}</strong>}
                <time>{text}</time>
                {scan && !isBrowserSession() && (
                  <ScanOptions
                    key={scan.id}
                    session={session}
                    scan={scan}
                    place={place}
                    onMoved={() => seek(null)}
                    onDelete={() => setDeleting(scan.id)}
                  />
                )}
              </>
            )
          }
        />
        <div className="line-side">
          {past && (
            <button className="now" onClick={() => seek(null)}>
              {arriving && <i className="live-dot pulse" />} Now
            </button>
          )}
          {(!past || e > 0.5) && (
            <Show lanes={all} alerts={alerts} marks={marks} hidden={hidden} show={show} />
          )}
        </div>
      </div>
      {news && (
        <News
          mark={news}
          camera={sensors.find((s) => s.id === news.sensorId)?.name}
          onOpen={() => {
            seek(news.t, news);
            dismiss();
          }}
          onClose={dismiss}
        />
      )}
      {deleting && (
        <Confirm
          title="Delete scan?"
          onClose={() => setDeleting(undefined)}
          onConfirm={async () => {
            await session.deleteScan(deleting);
            onDeleted(deleting);
            seek(null);
          }}
        />
      )}
    </footer>
  );
}
