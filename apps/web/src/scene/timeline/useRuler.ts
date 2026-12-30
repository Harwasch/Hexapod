import {
  useEffect,
  useEffectEvent,
  useRef,
  useState,
  type PointerEvent,
  type KeyboardEvent,
} from "react";
import type { Span } from "./axis";
import type { Mark } from "./marks";
import { snapScan, type Row } from "./rows";
import { clamp, duration, instant, neighbours, project, windowAt, zoom } from "./scale";

export interface Point {
  t: number;
  x: number;
  mark?: Mark;
}
interface Drag {
  view: Span;
  start: number;
  offset: number;
  row?: Row;
  mode: "seek" | "pan" | "range" | "pinch";
  distance: number;
  moved: boolean;
}
export function useRuler({
  full,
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
}: {
  full: Span;
  view: Span;
  change: (s: Span) => void;
  events: Mark[];
  rows: Row[];
  at: number;
  width: number;
  open: boolean;
  play: boolean;
  onOpen: (v: boolean) => void;
  onSeek: (t: number | null, m?: Mark) => void;
  onToggle: () => void;
  onGroup: (group: Mark[]) => void;
}) {
  const line = useRef<HTMLDivElement>(null);
  const [point, hover] = useState<Point | null>(null);
  const [selection, select] = useState<Span | null>(null);
  const hands = useRef(new Map<number, number>());
  const drag = useRef<Drag | null>(null);
  const tap = useRef({ time: 0, x: 0 });
  const xOf = (clientX: number) =>
    clamp(clientX - (line.current?.getBoundingClientRect().left ?? 0), 0, width);
  const scans = rows.find((r) => r.id === "scans")?.spans ?? [];
  const wheel = useEffectEvent((e: WheelEvent) => {
    e.preventDefault();
    hover(null);
    if (Math.abs(e.deltaX) > Math.abs(e.deltaY))
      change(windowAt(full, instant(view, e.deltaX / width), duration(view)));
    else
      change(
        zoom(
          full,
          view,
          Math.exp(clamp(e.deltaY * (e.deltaMode ? 0.04 : 0.003), -6, 6)),
          xOf(e.clientX) / width,
        ),
      );
  });
  useEffect(() => {
    const el = line.current;
    const turn = (e: WheelEvent) => wheel(e);
    el?.addEventListener("wheel", turn, { passive: false });
    return () => el?.removeEventListener("wheel", turn);
  }, []);
  function target(x: number, row?: Row, free = false) {
    const t = instant(view, x / width);
    if (free) return { t, x };
    const scan = !row || row.id === "scans" ? snapScan(scans, view, width, x) : undefined;
    const mark = neighbours(row?.events ?? events, view, width, x, 6)[0];
    return scan !== undefined ? { x, t: scan } : { x, t: mark?.t ?? t, mark };
  }
  // A tap in the handle's wide hit area still reaches the row underneath.
  // Only a drag claims the handle and preserves its offset from the finger.
  const rowOf = (e: PointerEvent) => {
    const target =
      (e.target as Element).closest("[data-row]") ??
      document.elementsFromPoint(e.clientX, e.clientY).find((el) => el.hasAttribute("data-row"));
    return rows.find((r) => r.id === target?.getAttribute("data-row"));
  };
  function seek(x: number, free: boolean, row?: Row) {
    const p = target(x, row, free);
    if (x >= width - 1 && view.end === full.end && !p.mark && p.t === full.end) onSeek(null);
    else onSeek(p.t, p.mark);
  }
  function down(e: PointerEvent<HTMLDivElement>) {
    if (e.button !== 0) return;
    // Suppress the compatibility mouse focus after a tap opens the event picker.
    if (e.pointerType === "touch") e.preventDefault();
    const x = xOf(e.clientX);
    hover(null);
    e.currentTarget.setPointerCapture(e.pointerId);
    hands.current.set(e.pointerId, x);
    const [a, b] = hands.current.values();
    if (a === undefined) return;
    if (b !== undefined) {
      select(null);
      drag.current = {
        view,
        start: (a + b) / 2,
        mode: "pinch",
        distance: Math.max(1, Math.abs(a - b)),
        moved: true,
        offset: 0,
      };
      return;
    }
    const row = open ? rowOf(e) : undefined;
    const knob = !!(e.target as Element).closest(".knob");
    const mode = !row || knob ? "seek" : row.id === "activity" ? "range" : "pan";
    drag.current = {
      view,
      start: x,
      mode,
      distance: 0,
      moved: false,
      row,
      offset: knob ? width * project(view, at) - x : 0,
    };
  }
  function move(e: PointerEvent<HTMLDivElement>) {
    const x = xOf(e.clientX);
    const d = drag.current;
    if (!d || !hands.current.has(e.pointerId)) {
      if (!play && e.pointerType === "mouse")
        hover(target(x, open ? rowOf(e) : undefined, e.altKey));
      return;
    }
    hands.current.set(e.pointerId, x);
    if (d.mode === "pinch") {
      const [a, b] = hands.current.values();
      if (a === undefined || b === undefined) return;
      const length = clamp(
        (duration(d.view) * d.distance) / Math.max(1, Math.abs(a - b)),
        1000,
        duration(full),
      );
      change(
        windowAt(full, instant(d.view, d.start / width) - (length * (a + b)) / (2 * width), length),
      );
      return;
    }
    if (!d.moved && Math.abs(x - d.start) < 4) return;
    d.moved = true;
    if (d.mode === "pan")
      change(windowAt(full, instant(d.view, (d.start - x) / width), duration(d.view)));
    else if (d.mode === "range") select({ start: Math.min(d.start, x), end: Math.max(d.start, x) });
    else seek(clamp(x + d.offset, 0, width), e.altKey);
  }
  function up(e: PointerEvent<HTMLDivElement>) {
    if (!hands.current.delete(e.pointerId) || hands.current.size) return;
    const d = drag.current;
    drag.current = null;
    select(null);
    if (!d || e.type !== "pointerup") return;
    if (d.moved) {
      if (d.mode === "range") {
        const x = xOf(e.clientX);
        change(
          windowAt(
            full,
            instant(d.view, Math.min(x, d.start) / width),
            (duration(d.view) * Math.abs(x - d.start)) / width,
          ),
        );
      }
      tap.current.time = 0;
      return;
    }
    const previous = tap.current;
    const now = performance.now();
    if (previous.time && now - previous.time < 320 && Math.abs(previous.x - e.clientX) < 22) {
      change(full);
      tap.current.time = 0;
      return;
    }
    tap.current = { time: now, x: e.clientX };
    if (!open) onOpen(true);

    const group =
      d.row && !e.altKey
        ? neighbours(d.row.events, view, width, d.start, e.pointerType === "touch" ? 16 : 6)
        : [];
    if (group.length > 1) return onGroup(group);
    if (group[0]) return onSeek(group[0].t, group[0]);
    seek(d.start, e.altKey, d.row);
  }
  function keys(e: KeyboardEvent) {
    const dir = e.key === "ArrowRight" || e.key === "PageUp" ? 1 : -1;
    const step = (ms: number) => onSeek(at + ms >= full.end ? null : Math.max(full.start, at + ms));
    switch (e.key) {
      case " ":
        onToggle();
        break;
      case "Enter":
        onOpen(!open);
        break;
      case "Home":
        onSeek(full.start);
        break;
      case "End":
        onSeek(null);
        break;
      case "PageUp":
      case "PageDown":
        step(Math.round((duration(view) * dir) / 10));
        break;
      case "ArrowRight":
      case "ArrowLeft": {
        const m = dir > 0 ? events.find((m) => m.t > at) : events.findLast((m) => m.t < at);
        if (e.shiftKey) step(dir * 1000);
        else if (m) onSeek(m.t, m);
        else onSeek(dir > 0 ? null : full.start);
        break;
      }
      case "+":
      case "-":
      case "ArrowUp":
      case "ArrowDown":
        change(
          zoom(
            full,
            view,
            e.key === "+" || e.key === "ArrowUp" ? 0.25 : 4,
            clamp(project(view, at), 0, 1),
          ),
        );
        break;
      default:
        return;
    }
    if (!open && e.key !== "Enter") onOpen(true);
    hover(null);
    e.preventDefault();
    e.stopPropagation();
  }
  return {
    line,
    point,
    selection,
    keys,
    handlers: {
      onPointerDown: down,
      onPointerMove: move,
      onPointerUp: up,
      onPointerCancel: up,
      onPointerLeave: () => hover(null),
    },
  };
}
