import { expect, test } from "vitest";
import type { Event } from "../store";
import { placedSince } from "./events";

test("only scene-placed events not seen before are returned, once", () => {
  const event = (id: string, kind: string) => ({ id, kind, payload: {} }) as Event;
  const seen = new Set(["old"]);
  const events = [event("old", "scene-placed"), event("e1", "scene-placed"), event("e2", "note")];
  expect(placedSince(events, seen).map((e) => e.id)).toEqual(["e1"]);
  expect(placedSince(events, seen)).toEqual([]);
  expect(seen.has("e2")).toBe(true);
});
