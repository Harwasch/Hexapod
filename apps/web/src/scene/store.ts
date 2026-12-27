import { createStore } from "zustand/vanilla";
import type { components } from "@twin/contracts";

export type Snapshot = components["schemas"]["Snapshot"];
export type Element = Snapshot["elements"][number];
export type Event = Snapshot["events"][number];
export type Delta = { version: number; ms: number; effectiveAt?: string; refresh?: boolean } & (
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
  edited: "#b04cff",
};
export const modelPrefix = "agent:model:";

/** Parsed row times, once per row object (rows are replaced, never edited, on change). */
const parsed = new WeakMap<object, [number, number | null]>();
function times(e: Element) {
  let hit = parsed.get(e);
  if (!hit) {
    hit = [Date.parse(e.createdAt), e.supersededAt ? Date.parse(e.supersededAt) : null];
    parsed.set(e, hit);
  }
  return hit;
}
/** When this revision appeared, epoch ms. */
export const appeared = (e: Element) => times(e)[0];
const eventTimes = new WeakMap<object, number>();
function eventTime(e: Event) {
  let hit = eventTimes.get(e);
  if (hit === undefined) {
    hit = Date.parse(e.time);
    eventTimes.set(e, hit);
  }
  return hit;
}

export function memory() {
  const store = createStore(() => ({
    version: 0,
    start: Date.now(),
    scans: [] as NonNullable<Snapshot["scans"]>,
    review: null as Snapshot | null,
    elements: [] as Element[],
    events: [] as Event[],
  }));
  // Every layer asks for the same instant each frame (the live head, or a seek), so the
  // answer is kept until the rows or the instant change. Callers only read it.
  let last: { ms: number; source: object; elements: Element[]; events: Event[] } | undefined;
  const at = (ms: number) => {
    const source = store.getState().review ?? store.getState();
    if (last?.ms !== ms || last.source !== source) {
      const { events, elements } = source;
      last = {
        ms,
        source,
        elements: elements.filter((e) => {
          const [created, superseded] = times(e);
          return created <= ms && (superseded === null || ms < superseded);
        }),
        events: events.filter((e) => eventTime(e) <= ms),
      };
    }
    return { elements: last.elements, events: last.events };
  };
  function apply(d: Delta) {
    const state = store.getState();
    if (d.version <= state.version) return true;
    if (d.refresh || d.version !== state.version + 1) return false;
    const next = { ...state, version: d.version };
    if (d.op === "upsert" || d.op === "remove") {
      const id = d.op === "upsert" ? d.element.id : d.id;
      // A room participant cannot certify a commit. Fetch the API snapshot
      // for model changes, including removals and multi-object publications.
      if (
        id.startsWith(modelPrefix) ||
        (d.op === "upsert" && (d.element.layer === "agent" || d.element.layer.startsWith("agent/")))
      )
        return false;
      const time = d.effectiveAt ?? new Date(d.ms).toISOString();
      // A backdated correction can split an interval already superseded here.
      // Reload the resolved head instead of making it the latest pose.
      if (state.elements.some((e) => e.id === id && Date.parse(e.createdAt) > Date.parse(time)))
        return false;
      next.elements = state.elements
        .filter((e) => !e.supersededAt || Date.parse(e.supersededAt) > d.ms - 30000)
        .map((e) => (e.id === id && !e.supersededAt ? { ...e, supersededAt: time } : e));
      if (d.op === "upsert") next.elements.push(d.element);
    } else if (d.op === "event")
      next.events = [...state.events.filter((e) => e.id !== d.event.revises), d.event].sort(
        (a, b) => Date.parse(a.time) - Date.parse(b.time),
      );
    store.setState(next);
    return true;
  }
  function load(s: Snapshot) {
    // A sensor joining triggers a roster refresh at the same revision. Preserve
    // the superseded rows accumulated since our initial snapshot.
    const scans = s.scans ?? [];
    store.setState({
      scans,
      start: Math.min(
        Date.parse(s.scene.createdAt),
        ...scans.map((scan) => Date.parse(scan.startedAt)),
      ),
    });
    if (s.scene.version > store.getState().version)
      store.setState({ version: s.scene.version, elements: s.elements, events: s.events });
  }
  return { store, at, apply, load };
}
