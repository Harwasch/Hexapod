import { useEffect, useRef, useState, type ReactNode } from "react";
import { ChevronRight, X } from "lucide-react";
import { NavigationChoice } from "../NavigationChoice";
import type { useRoomTools } from "../useRoomTools";
import type { usePanels } from "../usePanels";
import type { LayerName } from "../stage";
import { Measure } from "./Measure";
import { Opacity, Projection, type View } from "./View";
import "./expert.css";

const keys = {
  View: "V",
  Measure: "M",
  Time: "T",
  Events: "N",
  Camera: "C",
  Scan: "A",
  Improve: "I",
  Simulate: "S",
  Model: "B",
  Robot: "R",
  Draw: "D",
};
export type Section = keyof typeof keys;
export interface Outlet {
  simulator: boolean;
  section: Section;
  node: HTMLDivElement;
}

export function Switch({ name, on, change }: { name: string; on: boolean; change: () => void }) {
  return (
    <button role="switch" aria-label={name} aria-checked={on} onClick={change}>
      {name}
      <span />
    </button>
  );
}

const layers = [
  ["Photo", "Real"],
  ["Mesh", "Mesh"],
  ["Cameras", "Camera path"],
  ["Live", "Live"],
] as const;
export function Expert({
  view,
  cursor,
  sheet,
  tools,
  online,
  agent,
  simulator,
  history,
  on,
  layer,
  cameras,
  walls,
  toggle,
  improve,
  outlet,
  section,
  select,
}: {
  view: View;
  cursor: number | null;
  sheet: ReturnType<typeof usePanels>;
  tools: ReturnType<typeof useRoomTools>;
  online: boolean;
  agent: boolean;
  simulator: boolean;
  history: boolean;
  on: LayerName[];
  layer: (name: LayerName) => void;
  cameras: ReactNode;
  walls: ReactNode;
  toggle: () => void;
  improve: ReactNode;
  outlet: (node: HTMLDivElement | null) => void;
  section: Section;
  select: (s: Section) => void;
}) {
  const { mobile, show, close } = sheet;
  const [full, expand] = useState(false);
  useEffect(
    () => () => {
      view.projection(false);
      for (const name of [...layers.map(([name]) => name), "Agent model" as const])
        view.fade(name, 1);
    },
    [view, simulator],
  );
  const nav = useRef<HTMLDivElement>(null);
  const sections: Partial<Record<Section, ReactNode>> = {
    View: (
      <>
        {!simulator &&
          layers.map(([name, label]) => (
            <div className="tool-layer" key={name}>
              <Switch name={label} on={on.includes(name)} change={() => layer(name)} />
              <Opacity view={view} name={name} label={label} />
            </div>
          ))}
        {simulator && (
          <div className="tool-read">
            Model
            <Opacity view={view} name="Agent model" label="Model" />
          </div>
        )}
        {walls}
        {!simulator && <Projection view={view} />}
        <NavigationChoice />
        <Switch name="Grid" on={tools.grid} change={tools.toggleGrid} />
        <Switch name="Scale" on={tools.scale} change={tools.toggleScale} />
      </>
    ),
    ...(!simulator && { Measure: <Measure key={cursor ?? "now"} view={view} /> }),
    ...(online && { Time: true, Events: true }),
    ...(cameras && { Camera: cameras }),
    ...(online && { Scan: true }),
    ...(improve && { Improve: improve }),
    Simulate: <button onClick={toggle}>{simulator ? "Return to place" : "Simulate"}</button>,
    ...(simulator &&
      agent && {
        Model: <button onClick={() => show("model")}>Model and robot</button>,
        Robot: <button onClick={() => show("robot")}>Robot</button>,
      }),
    ...(!simulator && !history && { Draw: <button onClick={() => show("draw")}>Draw</button> }),
  };
  const names = Object.keys(sections) as Section[];
  const active = sections[section] ? section : "View";
  useEffect(() => {
    const chosen = nav.current?.querySelector<HTMLElement>('[aria-expanded="true"]');
    chosen?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
  }, [active, mobile]);
  useEffect(() => {
    function press(event: KeyboardEvent) {
      if (
        event.ctrlKey ||
        event.metaKey ||
        event.altKey ||
        event.repeat ||
        event.defaultPrevented ||
        document.querySelector("dialog[open]") ||
        (event.target instanceof Element &&
          event.target.closest("input,select,textarea,[contenteditable]"))
      )
        return;
      const name = names.find((n) => keys[n] === event.key.toUpperCase());
      if (!name || (name === "Robot" && event.target instanceof HTMLCanvasElement)) return;
      if (name === "Draw" && !document.querySelector(".draw-available")) return;
      event.preventDefault();
      select(name);
    }
    document.addEventListener("keydown", press);
    return () => document.removeEventListener("keydown", press);
  });
  const content = () => {
    const body = sections[active];
    return (
      <div className="tool-body" key={active}>
        {body === true ? <div ref={outlet} /> : body}
      </div>
    );
  };
  return (
    <section role="group" aria-label="Expert" className="expert" data-full={full}>
      <header>
        <h2>Expert</h2>
        {mobile ? (
          <button
            className="grow"
            aria-label={full ? "Half height" : "Full height"}
            onClick={() => expand(!full)}
          >
            <i />
          </button>
        ) : (
          <kbd>E</kbd>
        )}
        <button aria-label="Close Expert" onClick={mobile ? close : tools.toggleExpert}>
          <X />
        </button>
      </header>
      <div className="tool-sections" ref={nav}>
        {names.map((name) => (
          <div key={name} data-tool={name}>
            <button
              className="tool-name"
              aria-label={name}
              aria-expanded={active === name}
              onClick={() => select(name)}
            >
              {!mobile && <ChevronRight />}
              {name}
              {!mobile && <kbd>{keys[name]}</kbd>}
            </button>
            {!mobile && name === active && content()}
          </div>
        ))}
      </div>
      {mobile && content()}
    </section>
  );
}
