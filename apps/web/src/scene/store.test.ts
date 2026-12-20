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
