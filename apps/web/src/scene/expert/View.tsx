import { useRef, useState, useEffect } from "react";
import type { stage, LayerName } from "../stage";
import type { Axis } from "./optics";

export type View = ReturnType<typeof stage>;

export function Choices<T extends string>({
  label,
  options,
  value,
  select,
}: {
  label: string;
  options: readonly T[];
  value?: T;
  select: (v: T) => void;
}) {
  return (
    <div className="segments" role="group" aria-label={label}>
      {options.map((name) => (
        <button key={name} aria-pressed={value === name} onClick={() => select(name)}>
          {name}
        </button>
      ))}
    </div>
  );
}

export function Projection({ view }: { view: View }) {
  const [flat, set] = useState(view.flat);
  const [axis, face] = useState<Axis | undefined>(() => view.axis());
  useEffect(() => view.watchFrame(() => face(view.axis())), [view]);
  return (
    <>
      <div className="tool-read">
        Projection{" "}
        <Choices
          label="Projection"
          value={flat ? "Flat" : "Perspective"}
          options={["Perspective", "Flat"]}
          select={(choice) => {
            view.projection(choice === "Flat");
            set(view.flat());
          }}
        />
      </div>
      <div className="tool-read">
        View{" "}
        <Choices
          label="View"
          value={axis}
          options={["Top", "Front", "Side"] as const}
          select={(name) => view.face(name)}
        />
      </div>
    </>
  );
}
export function Opacity({ view, name, label }: { view: View; name: LayerName; label: string }) {
  const [percent, set] = useState(() => Math.round(view.opacity(name) * 100));
  function update(value: number) {
    const amount = Math.max(0, Math.min(value, 100));
    set(amount);
    view.fade(name, amount / 100);
  }
  return <Percent name={label + " opacity"} value={percent} change={update} initial={100} />;
}
export function Percent({
  name,
  value,
  change,
  initial,
}: {
  name: string;
  value: number;
  change: (n: number) => void;
  initial: number;
}) {
  const drag = useRef<{ x: number; value: number } | null>(null);
  return (
    <label className="tool-percent">
      <input
        aria-label={name}
        type="number"
        min={0}
        max={100}
        value={value}
        onFocus={(e) => e.target.select()}
        onDoubleClick={() => change(initial)}
        onPointerDown={(e) => {
          drag.current = { x: e.clientX, value };
          e.currentTarget.setPointerCapture(e.pointerId);
        }}
        onPointerMove={(e) => {
          if (!drag.current) return;
          const dx = e.clientX - drag.current.x;
          if (Math.abs(dx) > 2) change(drag.current.value + Math.round(dx / (e.shiftKey ? 10 : 1)));
        }}
        onLostPointerCapture={() => {
          drag.current = null;
        }}
        onChange={(e) => change(e.target.valueAsNumber || 0)}
      />
      %
    </label>
  );
}
