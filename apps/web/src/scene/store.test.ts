import { test, expect } from "vitest";
import { memory, type Element, type Snapshot } from "./store";
test("observations survive removal and a revision gap requests a snapshot", () => {
  const m = memory();
  expect(
    m.apply({
      op: "upsert",
      ms: 20,
      version: 1,
      element: {
        id: "a",
        layer: "big",
        class: "chair",
        createdAt: new Date(20).toISOString(),
        version: 1,
        pose: [],
        bounds: [],
        provenance: "observed",
        evidenceRefs: [],
        supersededAt: null,
      },
    }),
  ).toBe(true);
  expect(m.apply({ op: "version", version: 3, ms: 42 })).toBe(false);
  m.apply({ op: "remove", id: "a", version: 2, ms: 30 });
  m.load({
    scene: { name: "Room", id: "one", version: 2, createdAt: new Date(0).toISOString() },
    sensors: [],
    elements: [],
    events: [],
  });
  expect(m.at(19).elements).toHaveLength(0);
  expect(m.at(29).elements).toHaveLength(1);
  expect(m.at(30).elements).toHaveLength(0);
});

test("a corrected event replaces its predecessor without changing the replay snapshot", () => {
  const m = memory();
  const event = {
    time: new Date(10).toISOString(),
    version: 1,
    id: "original",
    kind: "removed",
    payload: {},
    elementRefs: ["chair"],
  };
  m.apply({ op: "event", version: 1, ms: 22, event });
  m.store.setState({
    review: {
      scene: { name: "Home", id: "scene", version: 1, createdAt: new Date(0).toISOString() },
      events: [event],
      elements: [],
      sensors: [],
    },
  });
  m.apply({
    op: "event",
    version: 2,
    ms: 38,
    event: { ...event, id: "revision", revises: "original", version: 2, kind: "occluded" },
  });
  expect(m.at(15).events.map((e) => e.kind)).toEqual(["removed"]);
  m.store.setState({ review: null });
  expect(m.at(15).events.map((e) => e.kind)).toEqual(["occluded"]);
  expect(m.apply({ op: "version", version: 3, ms: 40, refresh: true })).toBe(false);
});

test("worker model messages request the authoritative snapshot without changing the head", () => {
  const m = memory();
  const element: Element = {
    id: "agent:model:chair",
    layer: "agent/big",
    class: "chair",
    version: 1,
    pose: [],
    bounds: [],
    createdAt: new Date(1).toISOString(),
    supersededAt: null,
    evidenceRefs: [],
    provenance: "inferred",
  };
  for (const item of [element, { ...element, layer: "tiles" }, { ...element, id: "other" }]) {
    expect(m.apply({ op: "upsert", version: 1, ms: 1, element: item })).toBe(false);
  }
  expect(m.apply({ op: "remove", id: element.id, version: 1, ms: 1 })).toBe(false);
  expect(m.store.getState().version).toBe(0);
  expect(m.at(2).elements).toEqual([]);
});

test("each frame's instant is answered once, and identically to filtering the rows", () => {
  const m = memory();
  const row = (id: string, created: number, superseded: number | null): Element => ({
    id,
    layer: "mesh",
    class: "chunk",
    createdAt: new Date(created).toISOString(),
    supersededAt: superseded === null ? null : new Date(superseded).toISOString(),
    version: 1,
    pose: [],
    bounds: [],
    provenance: "observed",
    evidenceRefs: [],
  });
  const elements = [row("a", 10, 30), row("b", 20, null), row("c", 40, 50), row("d", 5, 5)];
  const event = (id: string, time: number) =>
    ({ id, time: new Date(time).toISOString() }) as unknown as Snapshot["events"][number];
  m.load({
    scene: { name: "Room", id: "one", version: 1, createdAt: new Date(0).toISOString() },
    sensors: [],
    elements,
    events: [event("e1", 15), event("e2", 45)],
  });
  const naive = (ms: number) => ({
    elements: elements.filter(
      (e) => Date.parse(e.createdAt) <= ms && (!e.supersededAt || ms < Date.parse(e.supersededAt)),
    ),
    events: m.store.getState().events.filter((e) => Date.parse(e.time) <= ms),
  });
  for (const ms of [0, 5, 10, 25, 30, 45, 50, Infinity]) expect(m.at(ms)).toMatchObject(naive(ms));
  const head = m.at(Infinity);
  expect(m.at(Infinity).elements).toBe(head.elements);
  expect(head.elements.map((e) => e.id)).toEqual(["b"]);
  m.apply({ op: "remove", id: "b", version: 2, ms: 60 });
  // A change replaces the rows: the next frame sees it.
  expect(m.at(Infinity).elements).toEqual([]);
  expect(m.at(55).elements.map((e) => e.id)).toEqual(["b"]);
});
