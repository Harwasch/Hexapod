import { expect, test } from "vitest";
import type { Event } from "../store";
import { tidy } from "./alerts";
import { inRow, mark, place, rowsOf, type Mark } from "./marks";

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

test("a hit of an alert says it in the owner's words, on that alert's row", () => {
  const hit = mark(event("alert", { alertId: "a", label: "The door opened" }));
  expect(hit).toMatchObject({ text: "The door opened", row: "alert:a", icon: "alert", alert: "a" });
  expect(mark(event("alert"))).toBeNull();
});

test("up to three alerts have their own rows, more share one", () => {
  const alerts = ["a", "b", "c", "d"].map((id) => ({ id, text: "Alert " + id }));
  const hits = alerts.map(({ id }) => mark(event("alert", { alertId: id, label: id }))!);
  const change = mark(event("changed"))!;
  expect(rowsOf([change, ...hits.slice(1)], alerts).map((r) => r.name)).toEqual([
    "Alert b",
    "Alert c",
    "Alert d",
    "Changes",
  ]);
  const [all] = rowsOf(hits, alerts);
  expect(all).toMatchObject({ id: "alerts", name: "Alerts" });
  expect(hits.every((h) => inRow(h, "alerts"))).toBe(true);
  expect(inRow(change, "alerts")).toBe(false);
});

test("an alert is kept as what happens, however it was asked for", () => {
  for (const asked of [
    "tell me every time the back door opens",
    "Please notify me when the back door opens.",
    "every time that the back door opens",
    " the back door opens ",
  ])
    expect(tidy(asked)).toBe("The back door opens");
  expect(tidy("If")).toBe("If");
  expect(tidy("Ifan comes home")).toBe("Ifan comes home");
});
