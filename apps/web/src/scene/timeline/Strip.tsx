import {
  useEffect,
  useLayoutEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type ReactNode,
} from "react";

import { Above } from "./Above";
import type { Axis } from "./axis";
import type { Geometry } from "./geometry";
import { DeviceIcon, MarkIcon } from "./icons";
import { SHORT, shortAt, type Lane } from "./lanes";
import { inRow, place, type Fan, type Mark, type Placed, type RowInfo } from "./marks";
import { clock, day } from "./times";

/** Slider steps across the whole line: positions, not times. */
const STEPS = 1_000_000;
/** The canvas reaches this far past the line's ends, for the glow of what sits on them. */
const PAD = 22;
function type(style: CSSStyleDeclaration) {
  return style.getPropertyValue("--type-small") + " " + style.getPropertyValue("--font");
}
const clamp = (v: number, a: number, b: number) => Math.min(b, Math.max(a, v));

export interface Point {
  /** Pixels from the line's left end. */
  x: number;
  /** Pixels from the top of the line. */
  y: number;
  t: number;
  mark?: Mark;
}

let ruler: CanvasRenderingContext2D | null | undefined;
function measure(text: string) {
  ruler ??= document.createElement("canvas").getContext("2d");
  if (!ruler) return text.length * 6;
  ruler.font = "500 " + type(getComputedStyle(document.documentElement));
  return ruler.measureText(text).width;
}

function draw(
  canvas: HTMLCanvasElement,
  {
    axis,
    lanes,
    geometry: g,
    e,
    width,
    at,
    cursor,
    live,
    marks,
  }: {
    axis: Axis;
    lanes: Lane[];
    geometry: Geometry;
    e: number;
    width: number;
    at: (x: number) => number;
    cursor: number;
    live: boolean;
    marks: Mark[];
  },
) {
  const c = canvas.getContext("2d");
  if (!c) return;
  const ratio = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.round((width + PAD * 2) * ratio);
  const h = Math.round(g.height * ratio);
  if (canvas.width !== w || canvas.height !== h) {
    canvas.width = w;
    canvas.height = h;
  }
  c.setTransform(ratio, 0, 0, ratio, PAD * ratio, 0);
  c.clearRect(-PAD, 0, width + 2 * PAD, g.height);
  const round = (x0: number, x1: number, y: number, height: number, r: number, fill: string) => {
    c.fillStyle = fill;
    c.beginPath();
    c.roundRect(x0, y, Math.max(1.5, x1 - x0), height, r);
    c.fill();
  };
  /** What is behind the handle at full strength, what is ahead of it dim. */
  const both = (paint: (past: boolean) => void) => {
    for (const past of [true, false]) {
      c.save();
      c.beginPath();
      if (past) c.rect(-PAD, 0, Math.max(0, cursor + PAD), g.height);
      else c.rect(cursor, 0, width + PAD - cursor, g.height);
      c.clip();
      c.globalAlpha = past ? 1 : 0.4;
      paint(past);
      c.restore();
    }
  };
  const [top, bottom] = g.box;
  const last = axis.stretches.at(-1);
  const style = getComputedStyle(canvas);
  const colour = (name: string) => style.getPropertyValue(name);
  c.font = "500 " + type(style);
  if (e < 0.5) {
    // The same time axis and filters as the rows. Count observations per screen
    // column, with a short tick for the start and end of each recording.
    const bins = new Map<number, number>();
    const add = (t: number) => {
      const x = Math.round(at(axis.toX(t)) / 3) * 3;
      if (x >= 0 && x <= width) bins.set(x, (bins.get(x) ?? 0) + 1);
    };
    for (const lane of lanes)
      for (const span of lane.spans) {
        add(span.start);
        add(span.end);
      }
    for (const mark of marks) add(mark.t);
    c.fillStyle = colour("--line");
    c.fillRect(0, 39, width, 1);
    c.fillStyle = colour("--mute");
    for (const [x, n] of bins) {
      const h = Math.min(22, 4 + 5 * Math.log2(n));
      c.fillRect(x, 39 - h, 2, h);
    }
    c.fillText(day(axis.toT(clamp(-at(0) / (at(1) - at(0)), 0, 1))), 0, 13);
    const end = day(axis.toT(clamp((width - at(0)) / (at(1) - at(0)), 0, 1)));
    c.fillText(end, width - c.measureText(end).width - 10, 13);
    c.fillStyle = colour(cursor === width && live ? "--live" : "--ink");
    c.fillRect(Math.round(cursor) - 1, 6, 1, 36);
    c.fillRect(Math.round(cursor) - 7, 6, 7, 1);
    return;
  }
  const lastName = last ? (live ? "Live" : last.day ? day(last.t0) : clock(last.t0)) : "";
  const lastX = last ? Math.min(at(last.x0), width + PAD - 6 - c.measureText(lastName).width) : 0;
  let free = -Infinity;
  for (const s of axis.stretches) {
    const x0 = at(s.x0);
    const x1 = at(s.x1);
    if (x1 < -PAD - 80 || x0 > width + PAD + 10) continue;
    round(x0 - 1, x1 + 1, top - 1, bottom - top + 2, 3 + 4 * e, colour("--raised"));
    lanes.forEach((lane, i) => {
      for (const span of lane.spans) {
        const from = Math.max(span.start, s.t0);
        const to = Math.min(span.end, s.t1);
        if (to < from) continue;
        const scale = (x1 - x0) / (s.t1 - s.t0);
        const whole = from === span.start && to === span.end;
        const more = whole ? Math.max(0, SHORT - (to - from) * scale) / 2 : 0;
        both(() =>
          round(
            x0 + (from - s.t0) * scale - more,
            x0 + (to - s.t0) * scale + more,
            g.laneY(i) - g.lane / 2,
            g.lane,
            1 + (g.lane / 2 - 1) * e,
            colour(lane.tint),
          ),
        );
      }
    });
    if (!lanes.length)
      both((past) => round(x0, x1, g.middle - 2, 4, 2, colour(past ? "--mute" : "--line")));
    const name = s === last ? lastName : s.day ? day(s.t0) : clock(s.t0);
    const x = s === last ? lastX : x0;
    const size = c.measureText(name).width;
    const fits = x > free + 12 && (s === last || x + size + 12 < lastX);
    if (x0 >= -2 && fits) {
      c.fillStyle = colour(s === last && live ? "--live" : "--mute");
      c.fillText(name, x, g.height - 5);
      free = x + size;
    }
  }
  c.fillStyle = colour("--ink");
  c.fillRect(cursor - 1, 4, 2, bottom - 2);
}

/** The line itself: device lines, marks and the handle. Drag to look back, tap to open. */
export function Strip({
  axis,
  geometry,
  e,
  lanes,
  rows,
  marks,
  cursor,
  play,
  live,
  arriving,
  selected,
  text,
  onToggle,
  onSeek,
  onPick,
  onOpen,
  onNear,
  card,
  bubble,
}: {
  axis: Axis;
  geometry: Geometry;
  e: number;
  lanes: Lane[];
  rows: RowInfo[];
  marks: Mark[];
  /** The instant shown, or null for now. */
  cursor: number | null;
  play: boolean;
  live: boolean;
  arriving: boolean;
  selected: Mark | null;
  /** The instant shown, in words. */
  text: string;
  onToggle: () => void;
  onSeek: (t: number | null, mark?: Mark) => void;
  onPick: (mark: Mark) => void;
  onOpen: () => void;
  onNear: () => void;
  /** What stands over the point under the mouse. */
  card: (point: Point) => ReactNode;
  /** What stands over the handle. */
  bubble: ReactNode;
}) {
  const line = useRef<HTMLDivElement>(null);
  const canvas = useRef<HTMLCanvasElement>(null);
  const [width, setWidth] = useState(0);
  const [zoom, setZoom] = useState(1);
  const [scroll, setScroll] = useState(0);
  const [stack, setStack] = useState("");
  const [point, setPoint] = useState<Point | null>(null);
  useLayoutEffect(() => {
    const node = line.current;
    if (!node) return;
    setWidth(node.clientWidth);
    const watch = new ResizeObserver(() => setWidth(node.clientWidth));
    watch.observe(node);
    return () => watch.disconnect();
  }, []);

  const wide = width * zoom;
  const most = Math.max(0, wide - width);
  const head = cursor === null ? 1 : axis.toX(cursor);
  // Zoomed in, the handle stays in sight while it plays.
  const ahead = head * wide - clamp(scroll, 0, most);
  const lost = play && (ahead < 50 || ahead > width - 50);
  const left = clamp(lost ? head * wide - width / 2 : scroll, 0, most);
  const at = (x: number) => x * wide - left;
  const knob = at(head);
  useLayoutEffect(() => {
    if (canvas.current && width)
      draw(canvas.current, { axis, lanes, geometry, e, width, at, cursor: knob, live, marks });
  });

  useEffect(() => {
    if (!stack) return;
    const outside = (event: globalThis.PointerEvent) => {
      if (!line.current?.contains(event.target as Node)) setStack("");
    };
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [stack]);

  const opened = e > 0.5;
  const size = opened ? 24 : 20;
  const placed: (Placed & { y: number })[] = [];
  let fan: (Fan & { y: number }) | null = null;
  const visible = marks
    .map((mark) => ({ mark, x: at(axis.toX(mark.t)) }))
    .filter(({ x }) => x > -12 && x < width + 12);
  const groups = opened ? rows.map((r) => visible.filter((v) => inRow(v.mark, r.id))) : [visible];
  groups.forEach((group, i) => {
    const y = geometry.rowY(i);
    const result = place(group, size, width, stack);
    placed.push(...result.placed.map((p) => ({ ...p, y })));
    if (result.fan) fan = { ...result.fan, y };
  });
  const open = fan as (Fan & { y: number }) | null;

  /** The mark under a hand that is scrubbing: the line clicks onto it. */
  const near = (x: number) => {
    let best: Mark | undefined;
    let distance = 7;
    for (const v of visible) {
      const d = Math.abs(v.x - x);
      if (d < distance) {
        best = v.mark;
        distance = d;
      }
    }
    return best;
  };
  const timeAt = (x: number) => {
    const along = clamp(x, 0, width) + left;
    return shortAt(lanes, axis, wide, along) ?? axis.toT(along / wide);
  };
  const scrub = (x: number) => {
    const mark = near(x);
    if (mark) return onSeek(mark.t, mark);
    onSeek((clamp(x, 0, width) + left) / wide >= 0.999 ? null : timeAt(x));
  };

  const hands = useRef(new Map<number, number>());
  const drag = useRef({ from: 0, offset: 0, moved: false, knob: false, pinch: 0 });
  const finger = useRef(false);
  const skipClick = useRef(false);
  const xOf = (event: { clientX: number }) =>
    event.clientX - (line.current?.getBoundingClientRect().left ?? 0);
  function rescale(factor: number, x: number) {
    const next = clamp(zoom * factor, 1, axis.stretches.length > 12 ? 10 : 4);
    setScroll(((left + x) / zoom) * next - x);
    setZoom(next);
    setStack("");
    setPoint(null);
  }
  const pan = (dx: number) => setScroll(left + dx);
  const turned = useRef({ rescale, pan });
  useEffect(() => {
    turned.current = { rescale, pan };
  });
  useEffect(() => {
    const node = line.current;
    if (!node) return;
    // Not React's onWheel: it is passive, and the page must not scroll or zoom along.
    const wheel = (event: WheelEvent) => {
      event.preventDefault();
      if (Math.abs(event.deltaX) > Math.abs(event.deltaY)) turned.current.pan(event.deltaX);
      else turned.current.rescale(Math.exp(-event.deltaY * 0.0022), xOf(event));
    };
    node.addEventListener("wheel", wheel, { passive: false });
    return () => node.removeEventListener("wheel", wheel);
  }, []);

  function down(event: PointerEvent<HTMLDivElement>) {
    if (event.button > 0) return;
    setPoint(null);
    setStack("");
    const x = xOf(event);
    hands.current.set(event.pointerId, x);
    skipClick.current = false;
    if (hands.current.size === 1) {
      const onKnob = !!(event.target as Element).closest(".knob");
      drag.current = {
        from: x,
        offset: onKnob ? knob - x : 0,
        moved: false,
        knob: onKnob,
        pinch: 0,
      };
    } else drag.current.pinch = 0;
  }
  function move(event: PointerEvent<HTMLDivElement>) {
    const x = xOf(event);
    if (!hands.current.has(event.pointerId)) {
      const over = event.target as Element;
      if (event.pointerType !== "mouse" || play || over.closest(".mark, .fan, .above")) return;
      if (over.closest(".knob")) setPoint(null);
      else {
        setPoint({ x: clamp(x, 0, width), y: 0, t: timeAt(x) });
      }
      return;
    }
    hands.current.set(event.pointerId, x);
    const d = drag.current;
    const [a, b] = [...hands.current.values()];
    if (a !== undefined && b !== undefined) {
      const apart = Math.max(20, Math.abs(a - b));
      if (d.pinch) rescale(apart / d.pinch, (a + b) / 2);
      d.pinch = apart;
      d.moved = true;
      return;
    }
    if (!d.moved && Math.abs(x - d.from) > 5) {
      d.moved = true;
      // Only once it is a drag: a captured pointer's click would miss the handle.
      event.currentTarget.setPointerCapture?.(event.pointerId);
    }
    if (d.moved) scrub(x + d.offset);
  }
  function up(event: PointerEvent<HTMLDivElement>) {
    if (!hands.current.delete(event.pointerId)) return;
    const d = drag.current;
    if (d.moved) skipClick.current = true;
    if (event.type !== "pointerup" || hands.current.size || d.moved || d.knob) return;
    scrub(d.from);
    onOpen();
  }

  function keys(event: KeyboardEvent<HTMLInputElement>) {
    const t = cursor ?? axis.end;
    const step = (by: number) => {
      const x = head + by;
      onSeek(x >= 1 ? null : axis.toT(Math.max(0, x)));
    };
    const actions: Record<string, () => void> = {
      ArrowLeft: () => step(-0.01),
      ArrowRight: () => step(0.01),
      PageDown: () => step(-0.1),
      PageUp: () => step(0.1),
      Home: () => onSeek(axis.start),
      End: () => onSeek(null),
      " ": onToggle,
      Enter: onOpen,
      ArrowUp: () => {
        const next = marks.find((m) => m.t > t);
        if (next) onPick(next);
      },
      ArrowDown: () => {
        const next = marks.findLast((m) => m.t < t);
        if (next) onPick(next);
      },
    };
    const action = actions[event.key];
    if (!action) return;
    event.preventDefault();
    action();
  }

  const names: { key: string; y: number; name: string; icon: ReactNode; marks: number[] }[] = opened
    ? [
        ...rows.map((r, i) => ({
          key: r.id,
          y: geometry.rowY(i),
          name: r.name,
          icon: <MarkIcon icon={r.icon} />,
          marks: placed.filter((p) => inRow(p.mark, r.id)).map((p) => p.x),
        })),
        ...lanes.map((l, i) => ({
          key: l.id,
          y: geometry.laneY(i) - 12,
          name: l.name,
          icon: <DeviceIcon phone={l.phone} tint={l.tint} />,
          marks: [],
        })),
      ]
    : [];

  return (
    <div
      ref={line}
      className="track"
      style={{ height: geometry.height }}
      // The axis, for tests that seek to an instant: [t0, t1, x0, x1] per stretch.
      data-axis={JSON.stringify(axis.stretches.map((s) => [s.t0, s.t1, s.x0, s.x1]))}
      data-lanes={lanes.length}
      data-spans={lanes.reduce((n, l) => n + l.spans.length, 0)}
      onPointerEnter={onNear}
      onPointerDown={down}
      onPointerMove={move}
      onPointerUp={up}
      onPointerCancel={up}
      onPointerLeave={(event) => {
        // A finger "leaves" each time it lifts, before its tap counts.
        if (event.pointerType === "touch") return;
        setPoint(null);
        if (!hands.current.size) setStack("");
      }}
    >
      <input
        aria-label="Time"
        type="range"
        min={0}
        max={STEPS}
        value={Math.round(head * STEPS)}
        aria-valuetext={text}
        onKeyDown={keys}
        onChange={(event) => {
          const x = +event.target.value;
          onSeek(x >= STEPS ? null : axis.toT(x / STEPS));
        }}
      />
      <canvas ref={canvas} aria-hidden="true" />
      {names.map((n) => {
        // The first free spot of its row, so a name never covers a mark.
        const need = measure(n.name) + 14 + 5; // Icon and gap in .line-name.
        let x = 0;
        for (const m of n.marks.sort((a, b) => a - b)) {
          if (m + 16 < x) continue;
          if (m - 16 < x + need) x = m + 16;
          else break;
        }
        if (x + need > width) return null;
        return (
          <span
            key={n.key}
            className="line-name"
            style={{ left: x, top: n.y, opacity: clamp(e * 3 - 2, 0, 1) }}
          >
            {n.icon}
            {n.name}
          </span>
        );
      })}
      {open && <div className="fan" style={{ left: open.x, top: open.y, width: open.width }} />}
      {opened &&
        placed.map((p) => {
          const covered =
            !p.fanned && open?.y === p.y && Math.abs(p.x - open.x) < open.width / 2 + 12;
          return (
            <button
              key={p.mark.id}
              className={"mark " + (p.mark.alert ? "alerts" : p.mark.row)}
              aria-label={"Jump to " + p.mark.text}
              data-on={p.mark.id === selected?.id || undefined}
              data-later={(cursor !== null && p.mark.t > cursor) || undefined}
              data-fanned={p.fanned || undefined}
              style={{
                left: p.x,
                top: p.y,
                width: size,
                height: size,
                opacity: p.buried || covered ? 0 : open && !p.fanned ? 0.35 : 1,
                pointerEvents: covered ? "none" : undefined,
              }}
              onPointerDown={(event) => {
                event.stopPropagation();
                finger.current = event.pointerType === "touch";
              }}
              onPointerEnter={(event) => {
                if (event.pointerType !== "mouse") return;
                if (p.stack && p.stack !== stack) {
                  setStack(p.stack);
                  setPoint(null);
                } else setPoint({ x: p.x, y: p.y - size / 2, t: p.mark.t, mark: p.mark });
              }}
              onFocus={(event) => {
                if (!event.target.matches(":focus-visible")) return;
                setStack(p.stack);
                setPoint({ x: p.x, y: p.y - size / 2, t: p.mark.t, mark: p.mark });
              }}
              onBlur={() => setPoint(null)}
              onClick={() => {
                // A finger opens the stack first; a key or a mouse already has. Safari's click
                // doesn't say what clicked, so the press that led to it does.
                const touch = finger.current;
                finger.current = false;
                if (touch && p.stack && p.stack !== stack) return setStack(p.stack);
                setPoint(null);
                onPick(p.mark);
              }}
            >
              <MarkIcon icon={p.mark.icon} />
            </button>
          );
        })}
      <button
        className={"knob" + (live && cursor === null ? " live" : "")}
        aria-label="Time handle"
        data-arriving={arriving}
        hidden={width > 0 && (knob < -20 || knob > width + 20)}
        style={{ left: knob, top: geometry.middle, scale: String(1 + 0.22 * e) }}
        onClick={() => {
          if (skipClick.current) skipClick.current = false;
          else onOpen();
        }}
      ></button>
      {point ? (
        <Above className="line-card" x={point.x} y={point.y}>
          {card(point)}
        </Above>
      ) : (
        bubble && (
          <Above className="line-when" x={clamp(knob, 0, width)}>
            {bubble}
          </Above>
        )
      )}
    </div>
  );
}
