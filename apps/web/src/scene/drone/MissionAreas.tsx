import { useEffect, useId, useLayoutEffect, useRef } from "react";
import { Group, Matrix4, type Vector3 } from "three";
import type { join } from "../room";
import { kinds, project, type place } from "./areas";
import { badge, type Label } from "./badges";
import type { framing } from "./framing";

type Placed = ReturnType<typeof place>;
export function Areas({
  position,
  rows,
  lit,
  onView,
  session,
  fit,
}: {
  position: Vector3;
  rows: Placed;
  lit?: string;
  onView: (id?: string) => void;
  session: ReturnType<typeof join>;
  fit: ReturnType<typeof framing>;
}) {
  const ref = useRef<SVGSVGElement>(null);
  const hatch = useId();
  useLayoutEffect(() => {
    const svg = ref.current;
    if (!svg) return;
    delete svg.dataset.active;
    const paths = svg.querySelectorAll("polygon");
    const labels = svg.querySelectorAll<SVGGElement>("[data-badge]");
    const sizes = Array.from(labels, (l) => Math.ceil(l.getBBox().width / 2));
    // Place the question first even if an exclusion is painted above it.
    const order = rows.map((_, i) => i).reverse();
    const target = rows.findIndex((row) => row.zone.kind === "found" && row.zone.id === lit);
    if (target >= 0) order.unshift(...order.splice(order.indexOf(target), 1));
    const last = new Matrix4();
    const current = new Matrix4();
    let size = "";
    const overlay = session.view.attach(({ camera, renderer }, surfaces) => ({
      group: new Group(),
      frame(head: number) {
        const visible =
          head === Infinity && surfaces().some((s) => s.visible) && !renderer.domElement.inert;
        if (svg.dataset.active !== String(visible)) svg.dataset.active = String(visible);
        if (!visible) {
          size = "";
          onView();
          return;
        }
        const w = svg.clientWidth,
          h = svg.clientHeight;
        const card = lit
          ? svg.parentElement?.querySelector(".mission-question")?.getBoundingClientRect()
          : undefined;
        const frame = card && svg.getBoundingClientRect();
        const bottom = card && frame ? card.top - frame.top : h;
        const left = card && frame ? card.left - frame.left : 0;
        const right = card && frame ? card.right - frame.left : 0;
        current.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
        const drone = project([position], camera, w, h)[0];
        const spot = drone ? [Math.round(drone.x / 6), Math.round(drone.y / 6)].join(",") : "";
        const layout = `${w}x${h}:${bottom}:${spot}`;
        if (current.equals(last) && size === layout) return;
        size = layout;
        last.copy(current);
        const taken: Label[] = [];
        if (drone) taken.push({ ...drone, half: 30, rise: 26 });
        for (const i of order) {
          const row = rows[i],
            label = labels[i];
          if (!row || !label) continue;
          const pixels = project(row.points, camera, w, h);
          paths[i]?.setAttribute("points", pixels.map((p) => `${p.x},${p.y}`).join(" "));
          if (lit && row.zone.kind === "found" && lit === row.zone.id) {
            // The card lies on top of the room. Nobody says yes to an area it hides: its middle
            // and at least half of its corners are in the open.
            const open = (p: { x: number; y: number; clipped?: boolean }) =>
              !p.clipped &&
              p.x >= 0 &&
              p.x <= w &&
              p.y >= 0 &&
              p.y <= h &&
              (p.y <= bottom || p.x < left || p.x > right);
            const middle = {
              x: pixels.reduce((sum, p) => sum + p.x, 0) / pixels.length,
              y: pixels.reduce((sum, p) => sum + p.y, 0) / pixels.length,
            };
            const seen =
              pixels.length === row.points.length &&
              open(middle) &&
              pixels.filter(open).length * 2 >= pixels.length;
            onView(seen ? lit : undefined);
          }
          const at = badge(pixels, w, bottom, sizes[i] ?? 60, taken, row.zone.kind);
          label.style.visibility = at ? "" : "hidden";
          if (at) label.setAttribute("transform", at);
        }
      },
    }));
    // Only what gets scanned is framed, as large as it goes. An area that came up must not make
    // that smaller: the view slides to it instead.
    fit.set(
      rows.filter((r) => ["scan", "done"].includes(r.zone.kind)).flatMap((r) => r.points),
      rows[target]?.points,
    );
    return () => overlay.remove();
  }, [position, rows, lit, session, fit, onView]);
  useEffect(() => () => fit.set([]), [fit]);
  return (
    <svg className="mission-areas" ref={ref} aria-label="Mission" role="img">
      <defs>
        <pattern
          id={hatch}
          width="9"
          height="9"
          patternUnits="userSpaceOnUse"
          patternTransform="rotate(35)"
        >
          <rect width="9" height="9" fill="var(--recording)" fillOpacity=".1" />
          <path d="M0 0V9" stroke="var(--recording)" strokeWidth="3" opacity=".65" />
        </pattern>
      </defs>
      {rows.map(({ zone: a }) => {
        const { color, dash } = kinds[a.kind];
        const focus = a.id === lit && a.kind === "found";
        return (
          <polygon
            key={a.kind + a.id}
            data-area={a.kind}
            data-lit={focus || undefined}
            fill={a.kind === "avoid" ? "url(#" + hatch + ")" : color}
            fillOpacity={
              a.kind === "avoid" ? 1 : focus ? 0.26 : a.kind === "mayFly" ? 0.035 : 0.115
            }
            stroke={color}
            strokeDasharray={focus ? "" : dash}
            strokeWidth={focus ? 3 : 1.7}
            strokeLinejoin="round"
            strokeLinecap="round"
          >
            <title>{a.name}</title>
          </polygon>
        );
      })}
      {rows.map(({ zone: a }) => {
        const { label, color } = kinds[a.kind];
        const width = 20 + label.length * 7.4;
        return (
          <g key={a.kind + a.id} data-badge={a.kind}>
            <rect
              x={-width / 2}
              y="-12"
              width={width}
              height="24"
              rx="9"
              fill="var(--glass)"
              stroke={color}
              strokeOpacity=".5"
            />
            <text textAnchor="middle" y="4" fill={color}>
              {label}
            </text>
          </g>
        );
      })}
    </svg>
  );
}
