import { createStore } from "zustand/vanilla";
import type { components } from "@twin/contracts";

export type Snapshot = components["schemas"]["Snapshot"];
type Element = Snapshot["elements"][number];
type Event = Snapshot["events"][number];
export type Delta = { version: number; ms: number } & (
  | { op: "upsert"; element: Element }
  | { op: "remove"; id: string }
  | { op: "event"; event: Event }
  | { op: "version" }
);
export const provenance = {
  observed: "#e9edf2",
  inferred: "#0a5cff",
  predicted: "#ffb400",
  unknown: "#6b7380",
};
export function memory() {
  const store = createStore(() => ({
    version: 0,
    elements: [] as Element[],
    events: [] as Event[],
  }));
  const at = (ms: number) => {
    const { events, elements } = store.getState();
    return {
      elements: elements.filter(
        (e) =>
          Date.parse(e.createdAt) <= ms && (!e.supersededAt || ms < Date.parse(e.supersededAt)),
      ),
      events: events.filter((e) => Date.parse(e.time) <= ms),
    };
  };
  function apply(d: Delta) {
    const state = store.getState();
    if (d.version <= state.version) return true;
    if (d.version !== state.version + 1) return false;
    const next = { ...state, version: d.version };
    if (d.op === "upsert" || d.op === "remove") {
      const id = d.op === "upsert" ? d.element.id : d.id;
      next.elements = state.elements.map((e) =>
        e.id === id && !e.supersededAt ? { ...e, supersededAt: new Date(d.ms).toISOString() } : e,
      );
      if (d.op === "upsert") next.elements.push(d.element);
    } else if (d.op === "event") next.events = [...state.events, d.event];
    store.setState(next);
    return true;
  }
  function load(s: Snapshot) {
    // A sensor joining triggers a roster refresh at the same revision. Preserve
    // the superseded rows accumulated since our initial snapshot.
    if (s.scene.version > store.getState().version)
      store.setState({ version: s.scene.version, elements: s.elements, events: s.events });
  }
  return { store, at, apply, load };
}
