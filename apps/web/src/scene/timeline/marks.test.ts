import { expect, test } from "vitest";
import type { Event } from "../store";
import { mark, place, type Mark } from "./marks";

const event = (kind: string, payload: Record<string, unknown> = {}): Event => ({
  id: kind,
  kind,
  time: "2026-12-20T12:00:00Z",
  payload,
  elementRefs: [],
  version: 1,
  sensorId: null,
  revises: null,
});
const at = (id: string, x: number) => ({ mark: { id } as Mark, x });

test("a mark says what happened in words, and which camera saw it", () => {
  expect(mark(event("changed", { label: "Camera view", evidenceRefs: ["cam:17"] }))).toMatchObject({
    text: "Camera view changed",
    row: "changes",
    icon: "changed",
    sensorId: "cam",
  });
  expect(mark(event("lost", { label: "pet" }))).toMatchObject({
    text: "Pet left",
    row: "people",
    icon: "pet",
  });
});

test("a phone finding its place again is not an event for people", () => {
  expect(mark(event("relocalized"))).toBeNull();
});

test("marks apart stand alone; close ones form one stack with visible edges", () => {
  const { placed, fan } = place([at("a", 10), at("b", 200), at("c", 205)], 20, 400, "");
  expect(placed.map((p) => p.stack)).toEqual(["", "b+2", "b+2"]);
  expect(placed[2]!.x - placed[1]!.x).toBeGreaterThanOrEqual(5);
  expect(fan).toBeNull();
});

test("a big stack shows four, and opened it shows every one inside the line", () => {
  const marks = Array.from({ length: 12 }, (_, i) => at(String(i), 390 + i / 4));
  const closed = place(marks, 20, 400, "");
  expect(closed.placed.filter((p) => !p.buried)).toHaveLength(4);
  const { placed, fan } = place(marks, 20, 400, closed.placed[0]!.stack);
  expect(placed.every((p) => p.fanned && !p.buried)).toBe(true);
  expect(Math.max(...placed.map((p) => p.x))).toBeLessThanOrEqual(405);
  expect(placed[1]!.x - placed[0]!.x).toBeGreaterThanOrEqual(24);
  expect(fan).not.toBeNull();
});
