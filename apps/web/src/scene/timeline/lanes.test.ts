import { expect, test } from "vitest";
import { devices } from "../devices";
import type { Sensor } from "../room";
import type { Snapshot } from "../store";
import { axis } from "./axis";
import { lanes, shortAt, tints } from "./lanes";
import { photoAt, turns } from "./usePicture";

const sensor = (id: string, name: string, color = 0x4389ff): Sensor =>
  ({ id, name, color, kind: color === 0xffb400 ? "phone" : "tapo" }) as Sensor;
const scan = (id: string, sensorId: string | null, stoppedAt: string | null) =>
  ({ id, sensorId, startedAt: "2026-12-20T12:00:00Z", stoppedAt }) as NonNullable<
    Snapshot["scans"]
  >[number];
const start = Date.parse("2026-12-20T12:00:00Z");

test("a phone's line is its scans, the running one up to now", () => {
  const groups = devices([sensor("p", "iPhone", 0xffb400), sensor("c", "Door camera")]);
  const now = start + 90_000;
  const rows = lanes(groups, [scan("s", "p", null)], new Map(), now);
  // The camera has no known time, so it has no line.
  expect(rows).toMatchObject([{ name: "iPhone", tint: "--phone-1", spans: [{ start, end: now }] }]);
});

test("a scan whose phone is gone still shows", () => {
  const rows = lanes([], [scan("s", null, "2026-12-20T12:01:00Z")], new Map(), start);
  expect(rows).toMatchObject([{ name: "Scan", spans: [{ start, end: start + 60_000 }] }]);
});

test("a camera's line is when it was on; each device has its own colour", () => {
  const groups = devices([sensor("a", "Door"), sensor("b", "Room")]);
  const seen = new Map([["b", [{ start, end: start + 5 }]]]);
  expect(lanes(groups, [], seen, start)).toMatchObject([{ name: "Room", tint: "--camera-2" }]);
  expect(new Set(tints(groups).values()).size).toBe(2);
});

test("the picture is the last photo before the instant, and none when that is long ago", () => {
  const photo = (version: number, at: number) => ({
    class: "keyframe",
    version,
    createdAt: new Date(start + at).toISOString(),
  });
  const all = [photo(1, 0), photo(2, 1000), photo(3, 5000)] as Parameters<typeof photoAt>[0];
  expect(photoAt(all, start + 2000)?.version).toBe(2);
  expect(photoAt(all, start - 1)).toBeUndefined();
  expect(photoAt(all, start + 3_600_000)).toBeUndefined();
});

test("a photo is turned the way the phone was held", () => {
  const roll = (degrees: number) => {
    const half = (degrees * Math.PI) / 360;
    return [0, 0, 0, 0, 0, Math.sin(half), Math.cos(half)];
  };
  expect(turns(roll(0))).toBe(0);
  // The camera rolled left: its right edge points at the sky, so turn the picture back.
  expect(turns(roll(90))).toBe(3);
  expect(turns(roll(-90))).toBe(1);
  expect(turns(roll(180))).toBe(2);
});

test("a minute's scan inside a camera's day can still be hit", () => {
  const hour = 3_600_000;
  const spans = [{ start, end: start + 10 * hour }];
  const line = axis(spans, spans[0]!);
  const short = { start: start + 5 * hour, end: start + 5 * hour + 60_000 };
  const rows = [spans, [short]].map((s, i) => ({
    id: String(i),
    name: "",
    phone: i === 1,
    tint: "",
    spans: s,
  }));
  const x = line.toX(short.start) * 1000;
  expect(shortAt(rows, line, 1000, x + 3)).toBe(short.end);
  expect(shortAt(rows, line, 1000, x + 12)).toBeUndefined();
});
