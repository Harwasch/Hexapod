import { expect, test } from "vitest";
import type { Event } from "../store";
import { histogram, neighbours, zoom, ticks, project } from "./scale";
import { rowsOf } from "./rows";
import { tidy } from "./alerts";
import { mark, type Mark } from "./marks";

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
const at = (id: string, x: number) => ({ id, t: x }) as Mark;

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

const year = { start: 0, end: 365 * 86400000 };
test("a single event counts once, close events share a bin and gaps stay empty", () => {
  const view = { start: 0, end: 400 };
  const bins = histogram([at("a", 10), at("b", 200), at("c", 202), at("end", 400)], view, 400);
  expect(bins.filter(Boolean)).toEqual([1, 2, 1]);
  expect(bins[20]).toBe(0);
  expect(
    histogram([at("a", 10), at("b", 200), at("c", 202)], { start: 199, end: 203 }, 400).filter(
      Boolean,
    ),
  ).toEqual([1, 1]);
});
test("all twelve overlapping events can be picked, nearest first, at the edge", () => {
  const events = Array.from({ length: 12 }, (_, i) => at(String(i), 390 + i / 4));
  const found = neighbours(events, { start: 0, end: 400 }, 400, 393, 10);
  expect(found).toHaveLength(12);
  expect(found[0]).toBe(events.at(-1));
  expect(neighbours(events, { start: 0, end: 400 }, 400, 350, 10)).toHaveLength(0);
});
test("year to second holds the pointer and adapts the ticks", () => {
  const view = zoom(year, year, 1e-9, 0.4);
  expect(view.end - view.start).toBe(1000);
  expect(project(view, year.end * 0.4)).toBeCloseTo(0.4);
  expect(zoom(year, view, year.end, 1)).toEqual(year);
  expect(ticks(year, 960).length).toBeGreaterThan(3);
  expect(ticks(view, 320)[0]?.label).toMatch(/\d+:\d+:\d+/);
});

test("a hit of an alert says it in the owner's words, on that alert's row", () => {
  const hit = mark(event("alert", { alertId: "a", label: "The door opened" }));
  expect(hit).toMatchObject({ text: "The door opened", row: "alert:a", icon: "alert", alert: "a" });
  expect(mark(event("alert"))).toBeNull();
});

test("one or many alerts share Alerts and can still be filtered by id", () => {
  const hits = ["a", "b", "c", "d"].map((id) => mark(event("alert", { alertId: id, label: id }))!);
  const change = mark(event("changed"))!;
  for (const count of [1, 3, 4]) {
    const rows = rowsOf([], [change, ...hits.slice(0, count)], true);
    expect(rows.map((r) => r.name)).toEqual(["Activity", "Scans", "People", "Changes", "Alerts"]);
    expect(rows.at(-1)?.events).toEqual(hits.slice(0, count));
    expect(rows.at(-1)?.events.filter((m) => m.row !== "alert:a")).toHaveLength(count - 1);
  }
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
