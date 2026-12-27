import { expect, test, vi } from "vitest";
import { AHEAD_MS, past, snapshotAt, type History } from "./past";
import type { Snapshot } from "./store";

const iso = (ms: number) => new Date(ms).toISOString();
const stretch = (start: number | null, end: number): History => ({
  start: start === null ? null : iso(start),
  end: iso(end),
  sensors: [],
  elements: [],
});

test("moving inside a stretch reads nothing more", async () => {
  const fetch = vi.fn(() => Promise.resolve(stretch(1000, 9000)));
  const history = past(fetch);
  expect(history.find(5000)).toBeUndefined();
  const data = await history.load(5000);
  for (const t of [1000, 4321, 9000]) expect(history.find(t)).toBe(data);
  expect(history.find(999)).toBeUndefined();
  expect(history.find(9001)).toBeUndefined();
  expect(fetch).toHaveBeenCalledTimes(1);
});

test("asks made while a read is on its way wait for it instead of repeating it", async () => {
  const fetch = vi.fn((t: number) => Promise.resolve(stretch(t - 100, t + 100)));
  const history = past(fetch);
  await Promise.all([history.load(500), history.load(520), history.load(450)]);
  expect(fetch).toHaveBeenCalledTimes(1);
  await Promise.all([history.load(500), history.load(5000), history.load(5010)]);
  expect(fetch).toHaveBeenCalledTimes(2);
});

test("playback reads the next stretch before it runs out, but not past now", async () => {
  const fetch = vi.fn((t: number) => Promise.resolve(stretch(t, t + 100_000)));
  const history = past(fetch);
  await history.load(0);
  history.ahead(1000, 1e6);
  expect(fetch).toHaveBeenCalledTimes(1);
  history.ahead(100_001 - AHEAD_MS, 1e6);
  expect(fetch).toHaveBeenLastCalledWith(100_001);
  await vi.waitFor(() => expect(history.find(150_000)).toBeDefined());
  history.ahead(200_000, 201_000);
  expect(fetch).toHaveBeenCalledTimes(2);
});

test("a read that a correction overtook is not kept", async () => {
  let answer!: (h: History) => void;
  const history = past(() => new Promise((resolve) => (answer = resolve)));
  const read = history.load(5);
  history.clear();
  answer(stretch(null, 10));
  await read;
  expect(history.find(5)).toBeUndefined();
});

test("the place at an instant has only what was there then", () => {
  const sensor = (id: string, from: number, to: number | null, poses: number[]) =>
    ({
      id,
      registeredAt: iso(from),
      retiredAt: to === null ? null : iso(to),
      calibrations: poses.map((ms) => ({ createdAt: iso(ms), version: ms })),
      calibration: { version: 99 },
    }) as unknown as History["sensors"][number];
  const history = {
    ...stretch(null, 100),
    sensors: [sensor("a", 10, null, [20, 40]), sensor("b", 10, 25, []), sensor("c", 60, null, [])],
  };
  const head = {
    scans: [
      { id: "one", startedAt: iso(5), stoppedAt: iso(20) },
      { id: "two", startedAt: iso(25), stoppedAt: iso(50) },
      { id: "three", startedAt: iso(80), stoppedAt: null },
    ] as NonNullable<Snapshot["scans"]>,
    events: [{ time: iso(10) }, { time: iso(35) }] as Snapshot["events"],
  };
  const then = snapshotAt(history, 30, {} as Snapshot["scene"], head);
  expect(then.sensors.map((s) => [s.id, s.calibration?.version])).toEqual([["a", 20]]);
  expect(then.scans?.map((s) => [s.id, s.stoppedAt])).toEqual([
    ["one", iso(20)],
    ["two", null],
  ]);
  expect(then.events).toHaveLength(1);
  expect(snapshotAt(history, 15, {} as Snapshot["scene"], head).sensors[0]?.calibration).toBeNull();
});
