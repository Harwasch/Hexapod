import { useId, useLayoutEffect, useRef } from "react";
import { Group, Matrix4 } from "three";
import type { join } from "../room";
import { kinds, project, uncertainty, type place } from "./areas";
import type { framing } from "./framing";

type Placed = ReturnType<typeof place>;
interface Pixel {
  x: number;
  y: number;
}
type Label = Pixel & { half: number };

// Put each badge on one of its own edges, rear first. Prefer dropping
// a badge over covering another area’s measurement while orbiting.
function badge(points: Pixel[], width: number, height: number, half: number, taken: Label[]) {
  const edges = points.flatMap((p, i) => {
    const q = points[(i + 1) % points.length];
    if (!q) return [];
    return [{ x: (p.x + q.x) / 2, y: (p.y + q.y) / 2 }];
  });
  // Prefer the rear edge. The camera and its trail tend to sit along
  // the near edge while approaching a discovery.
  edges.sort((a, b) => a.y - b.y);
  for (const { x: anchor, y } of edges) {
    if (anchor < 8 || anchor > width - 8 || y < 18 || y > height - 18 || width < half * 2 + 12)
      continue;
    const x = Math.min(width - half - 6, Math.max(half + 6, anchor));
    if (taken.some((l) => Math.abs(l.x - x) < l.half + half + 4 && Math.abs(l.y - y) < 28))
      continue;
    taken.push({ x, y, half });
    return `translate(${Math.round(x)} ${Math.round(y)})`;
  }
}

export function Areas({
  rows,
  lit,
  onView,
  session,
  fit,
}: {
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
        const card = lit ? svg.parentElement?.querySelector(".mission-question") : null;
        const bottom = card
          ? card.getBoundingClientRect().top - svg.getBoundingClientRect().top
          : h;
        current.multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
        if (current.equals(last) && size === `${w}x${h}:${bottom}`) return;
        size = `${w}x${h}:${bottom}`;
        last.copy(current);
        const taken: Label[] = [];
        // Reverse painting order so the proposed area always gets first choice.
        for (let i = rows.length - 1; i >= 0; i--) {
          const row = rows[i],
            label = labels[i];
          if (!row || !label) continue;
          const pixels = project(row.points, camera, w, h);
          paths[i]?.setAttribute("points", pixels.map((p) => `${p.x},${p.y}`).join(" "));
          if (lit && row.zone.kind === "found" && lit === row.zone.id) {
            const shown =
              pixels.length === row.points.length &&
              pixels.every((p) => !p.clipped && p.x >= 0 && p.x <= w && p.y >= 0 && p.y <= bottom);
            onView(shown ? lit : undefined);
          }
          const at = badge(pixels, w, bottom, sizes[i] ?? 60, taken);
          label.style.visibility = at ? "" : "hidden";
          if (at) label.setAttribute("transform", at);
        }
      },
    }));
    const points = rows.flatMap((r) => r.points);
    fit.set(points, !!lit);
    return () => {
      overlay.remove();
      fit.set([], false);
    };
  }, [rows, lit, session, fit, onView]);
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
          <rect width="9" height="9" fill="#ff927e" fillOpacity=".1" />
          <path d="M0 0V9" stroke="#ff927e" strokeWidth="3" opacity=".65" />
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
        const error = uncertainty(a.error);
        const width = 27 + label.length * 7.4 + error.length * 6.8;
        return (
          <g key={a.kind + a.id} data-badge={a.kind}>
            <rect
              x={-width / 2}
              y="-12"
              width={width}
              height="24"
              rx="9"
              fill="#10161cf5"
              stroke={color}
              strokeOpacity=".5"
            />
            <text textAnchor="middle" y="4" fill={color}>
              {label}
              <tspan dx="7" fill="#e3e6e8">
                {error}
              </tspan>
            </text>
          </g>
        );
      })}
    </svg>
  );
}
