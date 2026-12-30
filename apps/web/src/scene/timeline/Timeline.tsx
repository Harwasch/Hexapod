import { createPortal } from "react-dom";
import { HistoryTools } from "../expert/HistoryTools";
import type { Outlet } from "../expert/Expert";
import { AlertRows } from "./AlertRows";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Pause, Play } from "lucide-react";
import { useStore } from "zustand";
import "./timeline.css";
import { Confirm } from "../Confirm";
import { isBrowserSession } from "../api";
import { devices, isVideoSource } from "../devices";
import type { join, Sensor } from "../room";
import { useAlerts, useNews } from "./alerts";
import { axis as build } from "./axis";
import { Card } from "./Card";
import { rowsOf } from "./rows";
import { duration, windowAt } from "./scale";
import type { Span } from "./axis";
import { usePopover } from "../usePopover";
import { recordings } from "./recordings";
import { useHidden } from "./look";
import { mark as markOf, type Mark } from "./marks";
import { News } from "./News";
import { ScanOptions } from "./ScanOptions";
import { Show, EventList } from "./Show";
import { Strip } from "./Strip";
import { day } from "./times";
import { useActivity } from "./useActivity";

import { useSeen } from "./useSeen";

type Session = ReturnType<typeof join>;
type TimeWindow = Span & { follow: boolean };

function visibleWindow(full: Span, range: TimeWindow) {
  const size = duration(range);
  return windowAt(full, range.follow ? full.end - size : range.start, size);
}

/** Playback moves time this often. */
const STEP_MS = 100;
/** Playback stops this long at each mark. */
const HOLD_MS = 900;
/** An event with no recording around it still gets a place on the line. */
const EVENT_MS = 30_000;
export function Timeline({
  session,
  place,
  sensors,
  live = false,
  open,
  setOpen,
  suspended,
  onCursor,
  outlet,
  onDeleted,
}: {
  session: Session;
  place: string;
  sensors: Sensor[];
  /** A scan is recording and its phone is sending now. */
  live?: boolean;
  open: boolean;
  setOpen: (value: boolean) => void;
  suspended: boolean;
  onCursor: (t: number | null) => void;
  /** A scan was deleted, so its Undo can be offered. */
  outlet?: Outlet | null;
  onDeleted: (scan: string) => void;
}) {
  const store = session.state.store;
  const scans = useStore(store, (s) => s.scans);
  const start = useStore(store, (s) => s.start);
  const events = useStore(store, (s) => s.events);
  const [cursor, updateCursor] = useState<number | null>(null);
  const [play, setPlay] = useState(false);
  const [selected, select] = useState<Mark | null>(null);
  if (suspended && play) setPlay(false);
  const [now, setNow] = useState(Date.now);
  const [deleting, setDeleting] = useState<string>();
  const [hidden, show] = useHidden();
  const alerts = useAlerts(place);

  const arriving = live || sensors.some((s) => s.fresh && isVideoSource(s.kind));

  useEffect(() => {
    if (!arriving) return;
    const timer = setInterval(() => setNow(Date.now()), 500);
    return () => clearInterval(timer);
  }, [arriving]);
  const activity = useActivity(place, start, live);
  const seen = useSeen(sensors, activity);
  const all = useMemo(
    () => recordings(devices(sensors), scans, seen, now),
    [sensors, scans, seen, now],
  );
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
  const axis = useMemo(() => {
    const spans = [
      ...all.flatMap((l) => l.spans),
      // An alert can arrive even when no camera is advancing the local clock.
      ...marks.map((m) => ({
        start: m.t - EVENT_MS,
        end: Math.max(m.t, Math.min(m.t + EVENT_MS, now)),
      })),
    ];
    return build(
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
  }, [all, marks, now, start, activity]);
  const sources = all.filter((s) => !hidden.has(s.phone ? "scans" : s.id));
  const shown = marks.filter((m) => !hidden.has(m.row) && !(m.alert && hidden.has("alerts")));
  const [order, setOrder] = useState<string[]>([]);
  const rank = (id: string) => (order.includes(id) ? order.indexOf(id) : order.length);
  const choices = rowsOf(all, marks, alerts.available || alerts.list.length > 0);
  const rows = rowsOf(sources, shown, choices.length > 1)
    .filter((r) => !hidden.has(r.id))
    .sort((a, b) => rank(a.id) - rank(b.id));
  const ordered = choices.sort((a, b) => rank(a.id) - rank(b.id));
  function move(id: string, dir: number) {
    const ids = ordered.map((r) => r.id);
    const i = ids.indexOf(id);
    ids.splice(i, 1);
    ids.splice(i + dir, 0, id);
    setOrder(ids);
  }
  const [dates, pins] = useState<number[]>([]);
  const [range, setRange] = useState<TimeWindow | null>(null);
  const view = !dates.length && range ? visibleWindow(axis, range) : axis;
  const change = (s: Span) =>
    setRange(
      duration(s) >= duration(axis)
        ? null
        : { ...s, follow: cursor === null && s.end === axis.end },
    );
  const [group, setGroup] = useState<Mark[]>([]);
  const { ref: chooser, open: choosing, setOpen: choose } = usePopover<HTMLDivElement>();
  const at = cursor ?? axis.end;
  // Follow explicit seeks and playback, while allowing a pan away from the playhead.
  function setCursor(t: number | null, full: Span) {
    updateCursor(t);
    setRange((previous) => {
      if (!previous) return null;
      const time = t ?? full.end;
      const current = visibleWindow(full, previous);
      const size = duration(current);
      const next =
        time >= current.start && time <= current.end
          ? current
          : windowAt(full, time - size / 2, size);
      return { ...next, follow: t === null };
    });
  }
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
            setCursor(null, axis);
            select(null);
            return;
          }
          let t = axis.toT(x);
          // At a stretch's end: on to the next one.
          if (t <= cursor) t = axis.stretches.find((s) => s.t0 > cursor)?.t0 ?? cursor + 1;
          const next = shown.find((m) => m.t > cursor && m.t <= t);
          setCursor(next?.t ?? t, axis);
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
    setCursor(t, axis);
    select(mark ?? null);
  }
  function toggle() {
    if (!play && cursor === null) setCursor(axis.start, axis);
    if (!play) select(null);
    setPlay(!play);
  }

  const past = cursor !== null;
  const footer = useRef<HTMLElement>(null);
  const grip = useRef(0);
  useLayoutEffect(() => {
    const node = footer.current;
    const page = node?.parentElement;
    if (!node || !page) return;
    const resize = new ResizeObserver(() =>
      page.style.setProperty(
        "--lift",
        String(open ? Math.max(0, node.offsetHeight - 55) : 0) + "px",
      ),
    );
    resize.observe(node);
    return () => {
      resize.disconnect();
      page.style.removeProperty("--lift");
    };
  }, [open]);
  const last = arriving ? "Live" : day(axis.end);
  const scan = past
    ? scans.findLast(
        (s) => s.stoppedAt && Date.parse(s.startedAt) <= at && at <= Date.parse(s.stoppedAt),
      )
    : undefined;
  const scanOptions = (scan: (typeof scans)[number], inline = false) =>
    !isBrowserSession() && (
      <ScanOptions
        inline={inline}
        key={scan.id}
        session={session}
        scan={scan}
        place={place}
        onMoved={() => seek(null)}
        onDelete={() => setDeleting(scan.id)}
      />
    );
  return (
    <footer className="line" ref={footer} data-open={open} data-past={past}>
      {outlet &&
        createPortal(
          <HistoryTools
            pins={pins}
            session={session}
            section={outlet.section}
            simulator={outlet.simulator}
            scans={scans}
            events={shown}
            at={at}
            seek={seek}
            options={(s) => scanOptions(s, true)}
            open={() => setOpen(true)}
          >
            <AlertRows alerts={alerts} marks={marks} hidden={hidden} show={show} />
            <EventList events={[...shown].reverse()} sensors={sensors} pick={(m) => seek(m.t, m)} />
          </HistoryTools>,
          outlet.node,
        )}
      <div className="line-dock" data-open={open} hidden={suspended && !open}>
        <button
          className="line-grip"
          aria-label={open ? "Shrink timeline" : "Expand timeline"}
          aria-expanded={open}
          onPointerDown={(e) => {
            grip.current = e.clientY;
            e.currentTarget.setPointerCapture(e.pointerId);
          }}
          onPointerUp={(e) => {
            if (Math.abs(e.clientY - grip.current) > 12) setOpen(e.clientY < grip.current);
          }}
          onClick={(e) => {
            if (!e.detail || Math.abs(e.clientY - grip.current) <= 12) setOpen(!open);
          }}
        />
        <button className="play" aria-label={play ? "Pause" : "Play"} onClick={toggle}>
          {play ? <Pause /> : <Play />}
        </button>
        <Strip
          dates={dates}
          axis={axis}
          view={view}
          change={change}
          open={open}
          devices={sources.length}
          spans={sources.reduce((n, l) => n + l.spans.length, 0)}
          rows={rows}
          events={shown}
          cursor={cursor}
          play={play}
          live={arriving}
          selected={selected}
          onToggle={toggle}
          onSeek={seek}
          onOpen={setOpen}
          onGroup={(group) => {
            setGroup(group);
            choose(true);
          }}
          onNear={() => session.prepare(at)}
          card={(point) => (
            <Card session={session} lanes={sources} sensors={sensors} point={point} />
          )}
          options={scan && scanOptions(scan)}
        />
        {open && choosing && (
          <div className="line-menu event-choice" ref={chooser} role="group" aria-label="Events">
            <EventList
              sensors={sensors}
              events={group}
              pick={(m) => {
                choose(false);
                seek(m.t, m);
              }}
            />
          </div>
        )}
        <div className="line-side">
          {(past || open) && (
            <button
              className="now"
              aria-label={past ? "Now" : last}
              onClick={() => {
                seek(null);
                setRange(null);
                setOpen(false);
              }}
            >
              {arriving && !past && <i className="live-dot pulse" />} {last}
            </button>
          )}
          {open && (
            <Show
              rows={ordered}
              move={move}
              alerts={alerts}
              marks={marks}
              hidden={hidden}
              show={show}
              events={shown}
              pick={(m) => seek(m.t, m)}
              fit={() => setRange(null)}
            />
          )}
        </div>
      </div>
      {news && (
        <News
          mark={news}
          camera={sensors.find((s) => s.id === news.sensorId)?.name}
          onOpen={() => {
            setOpen(true);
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
