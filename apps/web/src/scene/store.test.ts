import { test, expect } from "vitest";
import { memory } from "./store";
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
