import { expect, test } from "vitest";
import { axis, merge, PAUSE_MS } from "./axis";

const MIN = 60_000;
const HOUR = 60 * MIN;
/** Local noon: tests hold in any time zone. */
const noon = new Date(2026, 11, 20, 12).getTime();
const none = { start: noon, end: noon + 1000 };
const span = (from: number, minutes: number) => ({
  start: noon + from * MIN,
  end: noon + (from + minutes) * MIN,
});

test("only recorded time takes room, and quiet time is a hairline", () => {
  const line = axis([span(0, 10), span(50, 8)], none);
  expect(line.stretches).toHaveLength(2);
  const [a, b] = line.stretches;
  expect(a!.x0).toBe(0);
  expect(b!.x1).toBe(1);
  expect(b!.x0 - a!.x1).toBeCloseTo(0.005);
  expect(a!.x1 - a!.x0).toBeGreaterThan(b!.x1 - b!.x0);
  expect(line.start).toBe(noon);
  expect(line.end).toBe(noon + 58 * MIN);
});

test("positions and times agree both ways", () => {
  const line = axis([span(0, 10), span(50, 8), span(24 * 60, 300)], none);
  for (const t of [0, 3, 10, 50, 57.5, 24 * 60, 24 * 60 + 299].map((m) => noon + m * MIN))
    expect(Math.abs(line.toT(line.toX(t)) - t)).toBeLessThan(2);
  // Quiet time belongs to the end of the stretch before it.
  expect(line.toX(noon + 30 * MIN)).toBe(line.stretches[0]!.x1);
  expect(line.toX(noon - HOUR)).toBe(0);
  expect(line.toT(2)).toBe(line.end);
});

test("a short pause stays inside its stretch", () => {
  expect(merge([span(0, 1), span(1.5, 1)], PAUSE_MS)).toEqual([span(0, 2.5)]);
  expect(merge([span(0, 1), span(3, 1)], PAUSE_MS)).toHaveLength(2);
});

test("a camera that never stops is cut into days", () => {
  const line = axis([{ start: noon, end: noon + 72 * HOUR }], none);
  expect(line.stretches).toHaveLength(4);
  expect(line.stretches.every((s) => s.day)).toBe(true);
  expect(line.end).toBe(noon + 72 * HOUR);
});

test("many short recordings of a day join before they become noise", () => {
  const many = Array.from({ length: 200 }, (_, i) => span(i * 3, 0.5));
  expect(axis(many, none).stretches.length).toBeLessThanOrEqual(40);
});

test("a minute-long scan next to a whole camera day can still be touched", () => {
  const line = axis([span(-24 * 60, 1), { start: noon, end: noon + 11 * HOUR }], none);
  const [scan] = line.stretches;
  expect(scan!.x1 - scan!.x0).toBeGreaterThan(0.08);
});

test("a place with nothing recorded still has a line", () => {
  const line = axis([], none);
  expect(line.stretches).toHaveLength(1);
  expect(line.toX(none.end)).toBe(1);
});
