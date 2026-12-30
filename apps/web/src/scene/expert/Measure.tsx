import { useRef, useState, useEffect, useReducer } from "react";
import { createPortal } from "react-dom";
import type { Vector3 } from "three";
import { reading, modes, type Mode } from "./measure";
import { Choices, type View } from "./View";

export function Measure({ view }: { view: View }) {
  const { host, canvas } = view;
  const [mode, select] = useState<Mode>("Distance");
  const [unit, units] = useState<"m" | "ft">("m");
  const [points, set] = useState<Vector3[]>([]);
  const [aim, move] = useState<[number, number] | null>(null);
  const [, redraw] = useReducer((n: number) => n + 1, 0);
  const pressed = useRef<PointerEvent | undefined>(undefined);
  const [miss, missed] = useState(false);
  useEffect(() => view.watchFrame(redraw), [view]);
  useEffect(() => {
    const stop = new AbortController();
    const options = { signal: stop.signal, capture: true };
    function mark(x: number, y: number) {
      const point = view.point(x, y);
      missed(!point);
      if (point) set((prev) => (mode !== "Area" && prev.length === 2 ? [point] : [...prev, point]));
    }
    canvas.addEventListener(
      "pointerdown",
      (e) => {
        pressed.current = e.isPrimary && e.button === 0 ? e : undefined;
        move(null);
      },
      options,
    );
    canvas.addEventListener(
      "pointermove",
      (e) => {
        const start = pressed.current;
        if (start && Math.hypot(e.clientX - start.clientX, e.clientY - start.clientY) > 5)
          pressed.current = undefined;
      },
      options,
    );
    canvas.addEventListener(
      "pointerup",
      (e) => {
        const start = pressed.current;
        if (start?.pointerId !== e.pointerId) return;
        pressed.current = undefined;
        const box = canvas.getBoundingClientRect();
        mark((e.clientX - box.left) / box.width, (e.clientY - box.top) / box.height);
      },
      options,
    );
    canvas.addEventListener(
      "keydown",
      (e) => {
        if (!["Enter", "ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown"].includes(e.key)) return;
        e.preventDefault();
        e.stopImmediatePropagation();
        const [x, y] = aim ?? [0.5, 0.5];
        const dx = Number(e.key === "ArrowRight") - Number(e.key === "ArrowLeft");
        const dy = Number(e.key === "ArrowDown") - Number(e.key === "ArrowUp");
        const step = e.shiftKey ? 1 : 8;
        const clamp = (n: number) => Math.max(0, Math.min(1, n));
        move([
          clamp(x + (step * dx) / host.clientWidth),
          clamp(y + (step * dy) / host.clientHeight),
        ]);
        if (e.key === "Enter") mark(x, y);
      },
      options,
    );
    return () => stop.abort();
  }, [mode, aim, view, host, canvas]);
  const value = reading(points, mode, unit);
  const screen = points.map((p) => view.project(p));
  const coords = screen.map(
    ({ x, y }) => [((x + 1) * host.clientWidth) / 2, ((1 - y) * host.clientHeight) / 2] as const,
  );
  const middle = (i: 0 | 1) => coords.reduce((sum, p) => sum + p[i], 0) / coords.length;
  function clear() {
    set([]);
    missed(false);
  }
  return (
    <>
      <div className="tool-read">
        <Choices
          label="Measure"
          options={modes}
          value={mode}
          select={(m) => {
            clear();
            select(m);
            canvas.focus();
          }}
        />
      </div>
      <div className="tool-read">
        Points <output>{points.length}</output>
        <button
          disabled={!points.length}
          onClick={() => {
            set(points.slice(0, -1));
            missed(false);
          }}
        >
          Undo
        </button>
        <button disabled={!points.length} onClick={clear}>
          Clear
        </button>
      </div>
      <div className="tool-read">
        {mode}
        <output aria-label={mode} aria-live="polite">
          {value || "—"}
        </output>
        <Choices label="Units" value={unit} select={units} options={["m", "ft"] as const} />
      </div>
      {miss && <div role="status">No surface</div>}
      {createPortal(
        <svg className="measure-overlay" aria-hidden="true">
          {coords.length > 0 && screen.every((p) => Math.abs(p.z) <= 1) && (
            <>
              {mode === "Area" ? (
                <polygon points={coords.join(" ")} />
              ) : (
                <polyline points={coords.join(" ")} />
              )}
              {coords.map(([x, y], i) => (
                <circle key={i} cx={x} cy={y} r={4} />
              ))}
              {value && (
                <foreignObject x={middle(0) - 100} y={middle(1) - 36} width={200} height={30}>
                  <span className="surface-label">{value}</span>
                </foreignObject>
              )}
            </>
          )}
          {aim && (
            <path
              transform={`translate(${aim[0] * host.clientWidth} ${aim[1] * host.clientHeight})`}
              d="M-10 0 H10 M0 -10 V10"
            />
          )}
        </svg>,
        host,
      )}
    </>
  );
}
